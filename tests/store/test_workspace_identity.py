import json
import os
import subprocess
from contextlib import closing
from pathlib import Path

import pytest

from reflect.store.graph_normalize import rebuild_graph
from reflect.store.migrate import migrate
from reflect.store.pending_refresh import PendingRefreshState
from reflect.store.sqlite import connect_sqlite
from reflect.store.workspaces import (
    WorkspaceIdentity,
    WorkspaceResolver,
    WorkspaceStore,
    backfill_session_context,
)
from reflect.views.report_tabs import _semantic_graph


def _init_repository(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", "--template=", str(path)], check=True)


def _insert_session(conn, session_id, now, *, source_ref="", agent_id=None):
    conn.execute(
        """
        INSERT INTO sessions(
          id, agent_id, started_at, ended_at, status, source_ref, created_at, updated_at
        ) VALUES (?, ?, ?, ?, 'ok', ?, ?, ?)
        """,
        (session_id, agent_id, now, now, source_ref, now, now),
    )


def _insert_step(conn, session_id, step_id, seq, now, attrs):
    conn.execute(
        """
        INSERT INTO steps(
          id, session_id, seq, type, started_at, ended_at, status,
          raw_attrs_json, created_at, updated_at
        ) VALUES (?, ?, ?, 'tool_call', ?, ?, 'ok', ?, ?, ?)
        """,
        (step_id, session_id, seq, now, now, json.dumps(attrs), now, now),
    )


def _insert_tool(conn, session_id, step_id, tool_id, now, path):
    conn.execute(
        """
        INSERT INTO tool_calls(
          id, step_id, session_id, tool_name, tool_type, status,
          input_preview_redacted, raw_attrs_json, created_at, updated_at
        ) VALUES (?, ?, ?, 'Read', 'file', 'ok', ?, ?, ?, ?)
        """,
        (
            tool_id,
            step_id,
            session_id,
            json.dumps({"file_path": path}),
            json.dumps({"gen_ai.client.file_path": path}),
            now,
            now,
        ),
    )


@pytest.mark.parametrize("marker", ["empty-directory", "empty-file", "invalid-head"])
def test_invalid_git_metadata_cannot_replace_the_recorded_project_folder(tmp_path, marker):
    parent = tmp_path / "container"
    project = parent / "project"
    project.mkdir(parents=True)
    git = parent / ".git"
    if marker == "empty-file":
        git.write_text("")
    else:
        git.mkdir()
        if marker == "invalid-head":
            (git / "HEAD").write_text("not a Git reference\n")

    identity = WorkspaceResolver().resolve({"gen_ai.client.cwd": str(project)})
    assert identity is not None
    assert identity.root_path == str(project)
    assert identity.repo_root == ""


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="Requires Unix access checks")
def test_unreadable_metadata_retains_the_recorded_project_folder(tmp_path):
    locked = tmp_path / "locked"
    project = locked / "project"
    project.mkdir(parents=True)
    locked.chmod(0)
    try:
        try:
            identity = WorkspaceResolver().resolve({"gen_ai.client.cwd": str(project)})
        except OSError:
            pytest.fail("Unavailable local metadata must preserve the recorded folder")
        assert identity is not None and identity.root_path == str(project)
        assert identity.repo_root == ""
    finally:
        locked.chmod(0o700)


def test_workspace_resolver_prefers_specific_git_root(tmp_path):
    repo = tmp_path / "group" / "reflect"
    _init_repository(repo)

    identity = WorkspaceResolver().resolve({
        "code.workspace.root": str(tmp_path / "group"),
        "gen_ai.client.workspace": str(repo),
    })

    assert identity is not None
    assert identity.root_path == str(repo)
    assert identity.repo_root == str(repo)
    assert identity.rule_score == 0.98


@pytest.mark.parametrize("git_projects", [False, True])
def test_session_stays_with_first_recorded_project_after_directory_changes(tmp_path, git_projects):
    first, later = tmp_path / "first", tmp_path / "later"
    for project in (first, later):
        if git_projects:
            _init_repository(project)
        else:
            project.mkdir()
    now = "2026-12-01T10:00:00+00:00"
    with closing(connect_sqlite(tmp_path / "reflect.db")) as conn:
        migrate(conn)
        _insert_session(conn, "session", now)
        for seq, project in enumerate((first, later, later, later)):
            attrs = {"gen_ai.client.cwd": str(project)}
            if seq:
                attrs["vcs.repository.name"] = "later"
            _insert_step(conn, "session", f"step-{seq}", seq, now, attrs)
        old_workspace, old_repo = WorkspaceStore(conn).upsert(WorkspaceIdentity(
            root_path=str(later), label="later", source_key="gen_ai.client.cwd",
            rule_score=0.98, repo_root=str(later),
        ), now)
        conn.execute("UPDATE sessions SET workspace_id=?,repo_id=? WHERE id='session'", (old_workspace, old_repo))
        before = conn.execute("SELECT id,raw_attrs_json FROM steps ORDER BY seq").fetchall()
        backfill_session_context(conn, timestamp=now, session_ids={"session"})
        root = conn.execute("SELECT w.root_path FROM sessions s JOIN workspaces w ON w.id=s.workspace_id").fetchone()[0]
        assert root == str(first)
        if git_projects:
            assert conn.execute("SELECT r.name FROM sessions s JOIN repos r ON r.id=s.repo_id").fetchone()[0] == "first"
        else:
            assert conn.execute("SELECT repo_id FROM sessions WHERE id='session'").fetchone()[0] is None
        assert conn.execute("SELECT id,raw_attrs_json FROM steps ORDER BY seq").fetchall() == before


def test_workspace_resolver_rejects_root_and_home_context():
    resolver = WorkspaceResolver()

    assert resolver.resolve({"code.workspace.root": "/"}) is None
    assert resolver.resolve({"code.workspace.root": str(Path.home())}) is None


def test_workspace_resolver_trusts_explicit_hook_repository_identity(tmp_path):
    repo = tmp_path / "checkout-without-local-git-metadata"
    repo.mkdir()

    identity = WorkspaceResolver().resolve({
        "gen_ai.client.repository_root": str(repo),
        "vcs.repository.owner": "o11y-dev",
        "vcs.repository.name": "reflect",
        "vcs.ref.head.name": "agent/hook-facts",
        "gen_ai.client.repository.remote.sha256": "a" * 64,
    })

    assert identity is not None
    assert identity.root_path == str(repo)
    assert identity.repo_root == str(repo)
    assert identity.repo_owner == "o11y-dev"
    assert identity.repo_name == "reflect"
    assert identity.branch == "agent/hook-facts"
    assert identity.remote_hash == "a" * 64


def test_backfill_persists_hook_repository_metadata(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    repo = tmp_path / "reflect"
    repo.mkdir()
    now = "2026-07-22T10:00:00+00:00"
    try:
        migrate(conn)
        _insert_session(conn, "session-hook-repo", now)
        _insert_step(
            conn,
            "session-hook-repo",
            "step-hook-repo",
            0,
            now,
            {
                "gen_ai.client.repository_root": str(repo),
                "vcs.repository.owner": "o11y-dev",
                "vcs.repository.name": "reflect",
                "vcs.ref.head.name": "main",
                "gen_ai.client.repository.remote.sha256": "b" * 64,
            },
        )

        result = backfill_session_context(conn, timestamp=now)

        assert result["sessions_updated"] == 1
        assert PendingRefreshState(conn).capture().pending_for("graph") == {"session-hook-repo"}
        stored = conn.execute(
            "SELECT owner, name, branch, raw_json FROM repos"
        ).fetchone()
        assert tuple(stored[:3]) == ("o11y-dev", "reflect", "main")
        assert json.loads(stored[3])["remote_sha256"] == "b" * 64
    finally:
        conn.close()


def test_codex_spawn_lineage_repairs_retained_and_late_parent_sessions(tmp_path, monkeypatch):
    from reflect.store import migrate as migration_module

    conn = connect_sqlite(tmp_path / "reflect.db")
    now = "2026-11-18T12:00:00+00:00"
    migrations = migration_module.load_migrations()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(migration_module, "load_migrations", lambda: [m for m in migrations if m.version <= 57])
            migrate(conn)
        conn.execute("INSERT INTO agents(id,name,kind,created_at,updated_at) VALUES ('codex','codex','coding_agent',?,?)", (now, now))
        for sid in ("parent", "child", "late-child", "conflicting", "self", "review"):
            _insert_session(conn, sid, now, agent_id="codex")
        key = "source.subagent.thread_spawn.parent_thread_id"
        claims = (("child", "parent"), ("late-child", "late-parent"),
                  ("conflicting", "parent"), ("conflicting", "late-parent"), ("self", "self"))
        for seq, (child, parent) in enumerate(claims):
            _insert_step(conn, child, f"spawn-{seq}", seq, now, {key: parent, "code.workspace.root": str(tmp_path)})
            conn.execute("UPDATE steps SET origin_kind = 'native_session' WHERE id=?", (f"spawn-{seq}",))
        _insert_step(conn, "review", "review-step", 0, now, {"gen_ai.request.model": "codex-auto-review"})
        conn.commit()

        migrate(conn)
        assert dict(conn.execute("SELECT id,parent_session_id FROM sessions"))["child"] == "parent"
        assert PendingRefreshState(conn).capture().pending_for("graph") == {"child"}

        _insert_session(conn, "late-parent", now, agent_id="codex")
        review_file = tmp_path / "rollout-review.jsonl"
        review_file.write_text(json.dumps({"type": "session_meta", "payload": {
            "id": "review", "source": {"subagent": {"other": "guardian_review"}},
            "parent_thread_id": "parent",
        }}) + "\n", encoding="utf-8")
        changed: set[str] = set()
        backfill_session_context(conn, timestamp=now, changed_session_ids=changed,
                                 codex_native_files=[review_file])
        links = dict(conn.execute("SELECT id,parent_session_id FROM sessions"))
        assert links["late-child"] == "late-parent"
        assert links["review"] == "parent"
        assert {sid for sid, parent in links.items() if parent} == {"child", "late-child", "review"}
        assert {"late-child", "review"} <= changed
        assert backfill_session_context(conn, timestamp=now)["parents"] == 0
    finally:
        conn.close()


def test_backfill_and_graph_share_workspace_paths_and_parent_lineage(tmp_path):
    db = tmp_path / "reflect.db"
    repo = tmp_path / "reflect"
    (repo / ".git").mkdir(parents=True)
    now = "2026-07-15T10:00:00+00:00"
    conn = connect_sqlite(db)
    try:
        migrate(conn)
        conn.executemany(
            """
            INSERT INTO agents(id, name, kind, raw_json, created_at, updated_at)
            VALUES (?, ?, 'coding_agent', '{}', ?, ?)
            """,
            [("codex", "codex", now, now), ("claude", "claude", now, now)],
        )
        _insert_session(conn, "parent", now, agent_id="codex")
        _insert_session(
            conn,
            "child",
            now,
            source_ref=f"native_session:cursor:{repo}/agent-transcripts/parent/subagents/child.jsonl",
            agent_id="codex",
        )
        _insert_session(conn, "claude-peer", now, agent_id="claude")
        for session_id in ("parent", "child", "claude-peer"):
            step_id = f"step-{session_id}"
            attrs = {"code.workspace.root": str(repo)}
            _insert_step(conn, session_id, step_id, 1, now, attrs)
            _insert_tool(conn, session_id, step_id, f"tool-{session_id}-1", now, str(repo / "src/app.py"))
        _insert_tool(conn, "parent", "step-parent", "tool-parent-2", now, str(repo / "src/app.py"))
        conn.commit()

        changed: set[str] = set()
        result = backfill_session_context(
            conn,
            timestamp=now,
            changed_session_ids=changed,
        )
        rebuild_graph(conn)

        assert result["sessions_updated"] == 3
        assert result["workspaces"] == 1
        assert result["parents"] == 1
        assert changed == {"parent", "child", "claude-peer"}
        session_context = conn.execute(
            "SELECT id, workspace_id, repo_id, parent_session_id FROM sessions ORDER BY id"
        ).fetchall()
        assert len({row[1] for row in session_context}) == 1
        assert len({row[2] for row in session_context}) == 1
        child = next(row for row in session_context if row[0] == "child")
        assert child[3] == "parent"

        assert conn.execute(
            "SELECT COUNT(*) FROM graph_nodes WHERE kind = 'Workspace'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM graph_nodes WHERE kind = 'Path' AND label = 'src/app.py' AND session_id IS NULL"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM graph_nodes WHERE kind = 'Folder' AND label = 'src' AND session_id IS NULL"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM graph_edges WHERE kind = 'ran_in_workspace'"
        ).fetchone()[0] == 3
        assert conn.execute(
            "SELECT COUNT(*) FROM graph_edges WHERE kind = 'spawned_session'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT MAX(weight) FROM graph_edges WHERE kind = 'touched_folder' AND session_id = 'parent'"
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM graph_nodes WHERE kind = 'Folder' AND label IN ('**', '/Users')"
        ).fetchone()[0] == 0

        graph = _semantic_graph(conn, None)
        assert any(node["kind"] == "Workspace" for node in graph["nodes"])
        assert any(edge["kind"] == "ran_in_workspace" for edge in graph["edges"])
        scoped = _semantic_graph(conn, ["child"])
        assert {node["session_id"] for node in scoped["nodes"] if node["kind"] == "Session"} == {
            "parent",
            "child",
            "claude-peer",
        }
        assert {
            node["label"] for node in scoped["nodes"] if node["kind"] == "Agent"
        } == {"codex", "claude"}
        assert any(edge["kind"] == "spawned_session" for edge in scoped["edges"])
    finally:
        conn.close()


def test_preview_path_extraction_does_not_turn_shell_globs_into_folders(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    now = "2026-07-15T10:00:00+00:00"
    try:
        migrate(conn)
        _insert_session(conn, "session", now)
        _insert_step(conn, "session", "step", 1, now, {})
        conn.execute(
            """
            INSERT INTO tool_calls(
              id, step_id, session_id, tool_name, tool_type, status,
              input_preview_redacted, raw_attrs_json, created_at, updated_at
            ) VALUES ('tool', 'step', 'session', 'exec_command', 'shell', 'ok', ?, '{}', ?, ?)
            """,
            ('{"cmd":"rg **/SKILL.md and report CI/UI status"}', now, now),
        )
        conn.commit()

        rebuild_graph(conn)

        labels = {row[0] for row in conn.execute("SELECT label FROM graph_nodes WHERE kind = 'Folder'")}
        assert "**" not in labels
        assert "CI" not in labels
        assert "UI" not in labels
    finally:
        conn.close()


def test_file_path_recovers_only_verified_repository(tmp_path):
    repo = tmp_path / 'project'
    _init_repository(repo)
    resolver = WorkspaceResolver()
    identity = resolver.resolve({'gen_ai.client.file_path': str(repo / 'src' / 'app.py')})
    assert identity is not None
    assert identity.repo_root == str(repo)
    assert identity.root_path == str(repo)
    assert resolver.resolve({'gen_ai.client.file_path': str(tmp_path / 'notes.txt')}) is None


def test_file_paths_from_multiple_repositories_remain_ambiguous(tmp_path):
    roots = [tmp_path / name for name in ('one', 'two')]
    for root in roots:
        _init_repository(root)
    assert WorkspaceResolver().resolve_candidates(
        [('gen_ai.client.file_path', str(root / 'app.py')) for root in roots]
    ) is None
