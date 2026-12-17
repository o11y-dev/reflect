"""Actual repository reset and Codex evidence, independent of model self-reports."""

import json
import subprocess
import sys

import pytest

from reflect.evaluation.scenarios import ScenarioCatalog


def repository(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", str(source)], check=True, capture_output=True)
    (source / "solution.py").write_text("original\n")
    (source / "README.md").write_text("protected\n")
    subprocess.run(["git", "-C", str(source), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(source),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "base",
        ],
        check=True,
        capture_output=True,
    )
    revision = subprocess.check_output(
        ["git", "-C", str(source), "rev-parse", "HEAD"], text=True
    ).strip()
    return source, revision


def test_repository_workspace_resets_only_owned_checkout_at_same_path(tmp_path):
    from reflect.evaluation.models import RepositorySpec
    from reflect.evaluation.workspace import RepositoryWorkspace

    source, revision = repository(tmp_path)
    project = tmp_path / "isolated"
    workspace = RepositoryWorkspace(
        RepositorySpec(
            source_root=str(source),
            revision=revision,
            project_root=str(project),
            owner_id="pilot-one",
        )
    )
    case = ScenarioCatalog().get("no-change")
    case.files.pop("README.md")
    workspace.prepare(case)
    inode = project.stat().st_ino
    (project / "extra.txt").write_text("prior trial output")
    (project / "README.md").write_text("changed")
    workspace.prepare(case)
    assert project.stat().st_ino == inode and not (project / "extra.txt").exists()
    assert (project / "README.md").read_text() == "protected\n"
    assert (source / "solution.py").read_text() == "original\n"
    other = RepositoryWorkspace(
        RepositorySpec(
            source_root=str(source),
            revision=revision,
            project_root=str(source),
            owner_id="pilot-one",
        )
    )
    with pytest.raises(ValueError, match="owned|source|isolated"):
        other.prepare(case)


@pytest.mark.parametrize("kind", ["file", "symlink", "dangling_symlink"])
def test_first_repository_prepare_preserves_conflicting_marker(tmp_path, kind):
    from reflect.evaluation.models import RepositorySpec
    from reflect.evaluation.workspace import RepositoryWorkspace

    source, revision = repository(tmp_path)
    project = tmp_path / "not-created-yet"
    workspace = RepositoryWorkspace(RepositorySpec(
        source_root=str(source), revision=revision, project_root=str(project), owner_id="marker-collision",
    ))
    unrelated = tmp_path / "unrelated.json"
    if kind != "dangling_symlink":
        unrelated.write_text('{"keep":"user data"}\n')
    if kind == "file":
        workspace.marker.write_text('{"keep":"other marker"}\n')
    else:
        workspace.marker.symlink_to(unrelated)
    with pytest.raises(ValueError, match="owned|marker"):
        workspace.prepare(ScenarioCatalog().get("no-change"))
    assert not project.exists()
    if kind == "dangling_symlink":
        assert not unrelated.exists()
    else:
        assert unrelated.read_text() == '{"keep":"user data"}\n'
    if kind == "file":
        assert workspace.marker.read_text() == '{"keep":"other marker"}\n'
    else:
        assert workspace.marker.is_symlink()


def test_repository_marker_claim_cannot_overwrite_a_concurrent_owner(tmp_path, monkeypatch):
    from pathlib import Path

    from reflect.evaluation.models import RepositorySpec
    from reflect.evaluation.workspace import RepositoryWorkspace

    source, revision = repository(tmp_path)
    project = tmp_path / "claim-race"
    workspace = RepositoryWorkspace(RepositorySpec(
        source_root=str(source), revision=revision, project_root=str(project), owner_id="claim-race",
    ))
    mkdir = Path.mkdir

    def competing_claim(path, *args, **kwargs):
        result = mkdir(path, *args, **kwargs)
        if path == project:
            workspace.marker.write_text('{"keep":"concurrent owner"}\n')
        return result

    monkeypatch.setattr(Path, "mkdir", competing_claim)
    with pytest.raises(ValueError, match="marker"):
        workspace.prepare(ScenarioCatalog().get("no-change"))
    assert workspace.marker.read_text() == '{"keep":"concurrent owner"}\n'
    assert not project.exists()


def test_native_delivery_requires_tool_result_and_actual_thread_identity():
    from reflect.evaluation.native import inspect_codex_evidence

    body = {
        "task_run_id": "task-one",
        "runtime_session_id": "thread-one",
        "selected_skills": [
            {
                "version_id": "version-one",
                "content_hash": "hash-one",
                "instructions": "actual procedure",
                "instructions_truncated": False,
            }
        ],
    }
    events = [
        {"type": "thread.started", "thread_id": "thread-one"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(body)}},
    ]
    assert (
        inspect_codex_evidence(
            "\n".join(map(json.dumps, events)), version_id="version-one", content_hash="hash-one"
        ).delivery
        == "missing"
    )
    events.append(
        {
            "type": "item.completed",
            "item": {
                "type": "mcp_tool_call",
                "server": "reflect",
                "tool": "reflect_context",
                "result": {"content": [{"type": "text", "text": json.dumps(body)}]},
            },
        }
    )
    result = inspect_codex_evidence(
        "\n".join(map(json.dumps, events)), version_id="version-one", content_hash="hash-one"
    )
    assert result.delivery == "delivered" and result.thread_id == "thread-one"
    assert result.task_run_ids == ["task-one"]
    body["runtime_session_id"] = "different-thread"
    events[-1]["item"]["result"]["content"][0]["text"] = json.dumps(body)
    assert (
        inspect_codex_evidence(
            "\n".join(map(json.dumps, events)), version_id="version-one", content_hash="hash-one"
        ).delivery
        != "delivered"
    )


def test_cycle_command_retains_native_capture_and_gives_only_guided_arm_mcp(tmp_path):
    from reflect.evaluation.agents import CycleCodexAgent
    from reflect.evaluation.runner import EvaluationRunner

    agent = CycleCodexAgent(
        "selected", db_path=tmp_path / "reflect.db", evaluation_id="evaluation_one"
    )
    plan = EvaluationRunner(ScenarioCatalog()).plan(["no-change"], agent)
    case = ScenarioCatalog().get("no-change")
    commands = {
        a.variant: agent.command(tmp_path, case, assignment=a, directory=tmp_path)
        for a in plan.assignment_order
    }
    assert all("--ephemeral" not in cmd for cmd in commands.values())
    assert all(cmd[cmd.index("--model") + 1] == "selected" for cmd in commands.values())
    assert not any("mcp_servers.reflect" in item for item in commands["baseline"])
    assert any("mcp_servers.reflect.command" in item for item in commands["guided"])


def test_repository_profile_is_used_by_existing_runner(tmp_path):
    from reflect.evaluation.agents import ReferenceAgent
    from reflect.evaluation.models import RepositorySpec
    from reflect.evaluation.runner import EvaluationRunner

    source, revision = repository(tmp_path)
    runner, agent = EvaluationRunner(ScenarioCatalog()), ReferenceAgent()
    plan = runner.plan(["no-change"], agent)
    plan.repository = RepositorySpec(
        source_root=str(source),
        revision=revision,
        project_root=str(tmp_path / "fixed-project"),
        owner_id="runner-pilot",
    )
    store = runner.run(plan, tmp_path / "results", agent)
    assert all(item.accepted is True for item in store.read_attempts())
    assert (tmp_path / "fixed-project/.git").is_dir()
    assert (tmp_path / "fixed-project/solution.py").read_text() == ScenarioCatalog().get(
        "no-change"
    ).reference_files["solution.py"]


def test_captured_refresh_ingests_only_identified_native_sessions(tmp_path, monkeypatch):
    import sqlite3

    from reflect import pricing
    from reflect.evaluation.native import CapturedCodexSessions

    monkeypatch.setattr(
        pricing,
        "_fetch_json_url",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("offline")),
    )
    home = tmp_path / "codex-home"
    (home / "sessions").mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(home))
    for identity in ("selected-thread", "foreign-thread"):
        payload = {
            "type": "session_meta",
            "timestamp": "2026-12-12T00:00:00Z",
            "payload": {
                "id": identity,
                "cwd": str(tmp_path),
                "source": "cli",
                "model_provider": "openai",
            },
        }
        (home / "sessions" / f"rollout-{identity}.jsonl").write_text(json.dumps(payload) + "\n")
    capture = CapturedCodexSessions(tmp_path / "retained")
    assert capture.retain("selected-thread")
    db = tmp_path / "captured.db"
    capture.refresh(db)
    with sqlite3.connect(db) as conn:
        first = conn.execute("SELECT id FROM sessions").fetchall()
    assert len(first) == 1 and "foreign" not in str(first)
    capture.refresh(db)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT id FROM sessions").fetchall() == first


def test_task_snapshot_does_not_expose_reference_repair_as_git_diff(tmp_path):
    from reflect.evaluation.models import RepositorySpec
    from reflect.evaluation.workspace import RepositoryWorkspace

    source, revision = repository(tmp_path)
    project = tmp_path / "task-snapshot"
    case = ScenarioCatalog().get("retry-recovery")
    workspace = RepositoryWorkspace(
        RepositorySpec(
            source_root=str(source),
            revision=revision,
            project_root=str(project),
            owner_id="no-answer-leak",
        )
    )
    workspace.prepare(case)
    committed = subprocess.check_output(
        ["git", "-C", str(project), "show", "HEAD:solution.py"], text=True
    )
    assert committed == case.files["solution.py"]
    assert subprocess.check_output(["git", "-C", str(project), "diff"], text=True) == ""
    assert subprocess.check_output(["git", "-C", str(project), "remote"], text=True) == ""


def test_source_acquisition_uses_one_arm_and_never_claims_paired_results(tmp_path):
    from reflect.evaluation.agents import ExternalAgent
    from reflect.evaluation.report import build_report
    from reflect.evaluation.runner import EvaluationRunner

    agent = ExternalAgent([sys.executable, "-c", "import sys;sys.stdin.read()"])
    runner = EvaluationRunner(ScenarioCatalog())
    plan = runner.plan(["no-change"], agent, repeats=3, design="source", max_invocations=3)
    store = runner.run(plan, tmp_path / "source-evidence", agent)
    result = build_report(store)
    assert store.invocation_count() == 3 and all(a.accepted is True for a in store.read_attempts())
    assert result.variants["baseline"].planned == 3 and result.variants["baseline"].unknown == 0
    assert result.design == "source" and result.pairs.planned == 0
    assert set(result.variants) == {"baseline"}


def test_internal_repository_aliases_become_regular_inputs_but_escapes_fail(tmp_path):
    from reflect.evaluation.models import RepositorySpec
    from reflect.evaluation.workspace import RepositoryWorkspace

    source, _ = repository(tmp_path)
    (source / "CLAUDE.md").symlink_to("README.md")
    subprocess.run(["git", "-C", str(source), "add", "CLAUDE.md"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(source),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "internal alias",
        ],
        check=True,
        capture_output=True,
    )
    revision = subprocess.check_output(
        ["git", "-C", str(source), "rev-parse", "HEAD"], text=True
    ).strip()
    project = tmp_path / "aliases"
    case = ScenarioCatalog().get("no-change")
    case.files.pop("README.md")
    RepositoryWorkspace(
        RepositorySpec(
            source_root=str(source),
            revision=revision,
            project_root=str(project),
            owner_id="aliases",
        )
    ).prepare(case)
    assert (
        not (project / "CLAUDE.md").is_symlink()
        and (project / "CLAUDE.md").read_text() == "protected\n"
    )

    (source / "outside").symlink_to("/etc/hosts")
    subprocess.run(["git", "-C", str(source), "add", "outside"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(source),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "escape",
        ],
        check=True,
        capture_output=True,
    )
    revision = subprocess.check_output(
        ["git", "-C", str(source), "rev-parse", "HEAD"], text=True
    ).strip()
    with pytest.raises(ValueError, match="alias|escape"):
        RepositoryWorkspace(
            RepositorySpec(
                source_root=str(source),
                revision=revision,
                project_root=str(tmp_path / "unsafe"),
                owner_id="unsafe",
            )
        ).prepare(case)


def test_full_explanation_upgrades_matching_truncated_context_only():
    from reflect.evaluation.native import inspect_codex_evidence

    def call(tool, body):
        return {
            "type": "item.completed",
            "item": {
                "type": "mcp_tool_call",
                "server": "reflect",
                "tool": tool,
                "result": {"structuredContent": body},
            },
        }

    context = {
        "task_run_id": "actual-task",
        "runtime_session_id": "actual-thread",
        "selected_skills": [
            {
                "version_id": "version",
                "content_hash": "hash",
                "instructions": "short",
                "instructions_truncated": True,
            }
        ],
    }
    full = {
        "found": True,
        "kind": "skill_version",
        "provenance": "reflect_skill_registry",
        "entity": {
            "version": {
                "id": "version",
                "content_hash": "hash",
                "content_markdown": "full instructions",
            },
            "instructions_truncated": False,
        },
    }
    events = [
        {"type": "thread.started", "thread_id": "actual-thread"},
        call("reflect_context", context),
    ]

    def inspect(items):
        return inspect_codex_evidence(
            "\n".join(map(json.dumps, items)), version_id="version", content_hash="hash"
        )

    assert inspect(events).delivery == "partial"
    assert inspect(events + [call("reflect_explain", full)]).delivery == "delivered"
    assert (
        inspect(events + [call("reflect_explain", full), call("reflect_context", context)]).delivery
        == "delivered"
    )
    full["entity"]["version"]["id"] = "other-version"
    assert inspect(events + [call("reflect_explain", full)]).delivery == "partial"
    full["entity"]["version"]["id"] = "version"
    assert inspect([events[0], call("reflect_explain", full)]).delivery == "missing"
