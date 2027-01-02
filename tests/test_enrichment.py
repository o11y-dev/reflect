import json
import subprocess
from contextlib import closing

import pytest

from reflect import intent_analysis as ia
from reflect.delivery import Provider, attribute, history
from reflect.enrichment import Enrichment, ProjectPolicy
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite


@pytest.fixture
def store(tmp_path):
    return Enrichment(tmp_path / "reflect.db")


def answer(citations):
    return ia.Interpretation(
        family="review",
        objective="Review change",
        target="request",
        constraints=[],
        decisions=[],
        corrections=[],
        success_criteria=[],
        citations=citations,
    )


def test_reservation_cache_isolation_and_abstention(store, tmp_path, monkeypatch):
    policy = ProjectPolicy(project_root=str(tmp_path), agent="codex", model="model", daily_budget=2)
    store.configure(policy)
    packet = [["s", "user", "Review request"]]
    monkeypatch.setattr(ia, "invoke", lambda *_: (answer([0]), {}))
    assert ia.interpret(store, policy, packet, "v1")["citations"] == ["s"]
    monkeypatch.setattr(ia, "invoke", lambda *_: (answer([7]), {}))
    assert ia.interpret(store, policy, packet, "v1")["citations"] == ["s"]
    with pytest.raises(ValueError, match="invalid evidence"):
        ia.interpret(store, policy, packet, "v2")
    assert ia.interpret(store, policy, packet, "v3") is None
    assert store.read(str(tmp_path), "intent")["calls_today"] == 2
    assert "supersecret" not in ia.redact("password=supersecret")
    assert "example.com" not in ia.redact("contact x@example.com")


def test_history_reachable_and_cached(store, tmp_path, monkeypatch):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init", "-q")
    (tmp_path / "test").write_text("a\nb\n")
    git("add", "test")
    git(
        "-c",
        "user.name=test",
        "-c",
        "user.email=example@example.com",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        "first",
    )
    data = history(store, str(tmp_path), "2020-01-01")
    assert len(data) == 1 and data[0]["additions"] == 2
    first = data[0]["sha"]
    git(
        "-c",
        "user.name=test",
        "-c",
        "user.email=example@example.com",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--amend",
        "-qm",
        "rewrite",
    )
    data = history(store, str(tmp_path), "2020-01-01")
    assert len(data) == 1 and data[0]["sha"] != first
    from reflect import delivery

    original = delivery.git

    def cached(root, *args):
        assert args[0] not in ("log", "rev-list")
        return original(root, *args)

    monkeypatch.setattr(delivery, "git", cached)
    assert history(store, str(tmp_path), "2020-01-01") == data
    assert history(store, str(tmp_path), "2099-01-01") == []


@pytest.mark.parametrize("provider", ["github", "gitlab"])
def test_remote_history(provider, tmp_path, monkeypatch):
    client = Provider(
        ProjectPolicy(project_root=str(tmp_path), provider=provider, repository="org/test")
    )

    def get(path):
        if "check-runs" in path:
            return {"total_count": 0, "check_runs": []}
        if path.endswith("/approvals"):
            return {"approved_by": [{"user": {"username": "reader"}}]}
        return {
            "user": {"login": "writer"},
            "author": {"username": "writer"},
            "sha": "head",
            "source_branch": "feature",
            "head": {"sha": "head", "ref": "feature"},
            "commits": 1,
            "title": "Title",
            "created_at": "2026-01-01",
            "updated_at": "2026-02-01",
            "merged_at": "2026-02-01",
            "merge_commit_sha": "merge",
            "squash_commit_sha": "squash",
            "web_url": "https://example.com/test",
            "state": "closed",
        }

    monkeypatch.setattr(client, "get", get)
    monkeypatch.setattr(
        client,
        "pages",
        lambda path: [{"user": {"login": "reader"}, "state": "APPROVED"}]
        if path.endswith("reviews")
        else [{"id": "commit", "sha": "commit"}],
    )
    item = client.detail({"number": 7, "iid": 7})
    assert item["reviewers"] == ["reader"]
    assert item["commits"] == ["commit", "head", "merge", "squash"]


def seed(conn, root):
    migrate(conn)
    conn.executescript("""
    INSERT INTO workspaces(id,root_path,path_hash,label,source_key,created_at,updated_at) VALUES('w','root','h','label','test','t','t');
    INSERT INTO sessions(id,workspace_id,started_at,ended_at,status,created_at,updated_at) VALUES('s','w','2026-01-01','2026-01-02','completed','t','t');
    INSERT INTO execution_units(id,session_id,source,workspace_id,started_at,ended_at,status,boundary_json,created_at,updated_at)
    VALUES('u','s','test','w','2026-01-01','2026-01-02','completed','{"assessment":{"boundary":"closed"}}','t','t');
    INSERT INTO steps(id,session_id,seq,type,started_at,status,created_at,updated_at) VALUES('step','s',1,'prompt','2026-01-01','ok','t','t');
    INSERT INTO execution_unit_steps VALUES('u','step','s','t');
    INSERT INTO conversation_facts(id,step_id,session_id,kind,role,content_preview_redacted,created_at,updated_at)
    VALUES('cf','step','s','prompt','user','Review the change','t','t');
    INSERT INTO llm_calls(id,step_id,session_id,input_tokens,output_tokens,created_at,updated_at) VALUES('l','step','s',8,5,'t','t');
    """)
    conn.execute("UPDATE workspaces SET root_path=?", (root,))
    conn.commit()


@pytest.mark.parametrize(
    "input_tokens,output_tokens,cache_read,cache_write,reasoning,expected_tokens",
    [
        (8, 5, 0, 0, 3, 13),
        (8, 5, 100, 0, 3, 113),
        (8, 5, 0, 40, 3, 53),
        (8, 5, 100, 40, 3, 153),
        (0, 0, 100, 40, 0, 140),
    ],
    ids=["uncached", "cache-read", "cache-write", "mixed", "cache-only"],
)
def test_single_allocation_and_shared_work(
    store, tmp_path, input_tokens, output_tokens, cache_read, cache_write, reasoning, expected_tokens
):
    root = str(tmp_path)
    with closing(connect_sqlite(store.db_path)) as conn:
        seed(conn, root)
        item = next(ia.units(conn, root, "all"))
        assert list(ia.windows(conn, item)) == [[["step", "user", "Review the change"]]]
        conn.execute(
            """UPDATE llm_calls SET input_tokens=?,output_tokens=?,cache_read_input_tokens=?,
            cache_creation_input_tokens=?,reasoning_output_tokens=?,estimated_cost_usd=0.125
            WHERE id='l'""",
            (input_tokens, output_tokens, cache_read, cache_write, reasoning),
        )
        for i, url in [(1, "1"), (2, "2"), (3, "1")]:
            raw = json.dumps(
                {
                    "state": "confirmed",
                    "operation": "create",
                    "artifact_url": url,
                    "observed_at": "2026-01-01",
                }
            )
            conn.execute(
                """INSERT INTO evidence(id,step_id,session_id,kind,raw_json,created_at,updated_at)
              VALUES(?,'step','s','vcs_operation',?,'t','t')""",
                (str(i), raw),
            )
        changes = [{"url": str(i), "commits": []} for i in (1, 2)]
        assert attribute(conn, root, changes, [], "2025-01-01") == expected_tokens
        assert sum(c["tokens"] for c in changes) == 0
        assert sum(c["estimated_usd"] for c in changes) == 0
        assert sum(c["calls"] for c in changes) == 0
        conn.execute("DELETE FROM evidence WHERE id='2'")
        assert attribute(conn, root, changes, [], "2025-01-01") == 0
        assert changes[0]["tokens"] == expected_tokens
        assert changes[0]["estimated_usd"] == pytest.approx(0.125)
        assert changes[0]["calls"] == changes[0]["priced_calls"] == 1
        assert changes[1]["tokens"] == changes[1]["estimated_usd"] == 0


def test_project_run_preserves_recorded_evidence(store, tmp_path, monkeypatch):
    from reflect.backend_runtime import action_store_path
    from reflect.store.snapshots import PublishedSnapshotStore
    from reflect.store.sqlite import mark_snapshot
    from reflect.store.user_state import UserStateStore
    from reflect.store.user_state_migration import UserStateMigration

    root = str(tmp_path)
    with closing(connect_sqlite(store.db_path)) as conn:
        seed(conn, root)
    UserStateMigration(store.db_path, UserStateStore(action_store_path(store.db_path))).run()
    with closing(connect_sqlite(store.db_path)) as conn:
        mark_snapshot(conn, ready=True)
    PublishedSnapshotStore(store.db_path, reserve_bytes=0).publish(evidence_revision="test")
    store.configure(ProjectPolicy(project_root=root, agent="codex", model="test"))
    monkeypatch.setattr(ia, "invoke", lambda *_: (answer([0]), {}))
    assert ia.analyze(store, root, "all")["classified"] == 1
    assert ia.analyze(store, root, "all")["unchanged"] == 1
    assert store.read(root, "intent")["calls_today"] == 1
    policy, _ = store.policy(root)
    ia.interpret(
        store,
        policy,
        [["s", "user", "Partial source"]],
        "unused",
        item={"unit": "removed", "evidence": "partial"},
    )
    with closing(connect_sqlite(store.db_path)) as conn:
        conn.execute("""UPDATE execution_units SET boundary_json=json_set(boundary_json,
                     '$.assessment.input_digest','changed')""")
        mark_snapshot(conn, ready=True)
        conn.commit()
    PublishedSnapshotStore(store.db_path, reserve_bytes=0).publish(evidence_revision="changed")
    ia.analyze(store, root, "all")
    assert store.read(root, "intent")["calls_today"] == 3
    with store.open() as db:
        assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 1


def test_inferred_metrics_refresh_without_reclassifying_tasks(store, tmp_path, monkeypatch):
    from reflect.backend_runtime import action_store_path
    from reflect.store.snapshots import PublishedSnapshotStore
    from reflect.store.sqlite import mark_snapshot
    from reflect.store.user_state import UserStateStore
    from reflect.store.user_state_migration import UserStateMigration

    def insert(conn, table, **values):
        conn.execute(
            f"INSERT INTO {table}({','.join(values)}) VALUES({','.join('?' for _ in values)})",
            list(values.values()),
        )

    def usage(n):
        return json.dumps({
            "reflect.usage.grain": "request", "reflect.usage.input_semantics": "uncached",
            "gen_ai.usage.input_tokens": n, "gen_ai.usage.output_tokens": 5,
            "gen_ai.usage.cache_read.input_tokens": 0,
            "gen_ai.usage.cache_creation.input_tokens": 0,
        })

    root = str(tmp_path)
    with closing(connect_sqlite(store.db_path)) as conn:
        seed(conn, root)
        insert(conn, "sessions", id="s2", workspace_id="w", started_at="2026-02-01",
               ended_at="2026-02-02", status="completed", created_at="t", updated_at="t")
        insert(conn, "execution_units", id="u2", session_id="s2", source="test", workspace_id="w",
               started_at="2026-02-01", ended_at="2026-02-02", status="completed",
               boundary_json='{"assessment":{"boundary":"closed"}}', created_at="t", updated_at="t")
        insert(conn, "steps", id="step2", session_id="s2", seq=1, type="prompt",
               started_at="2026-02-01", status="ok", created_at="t", updated_at="t")
        conn.execute("INSERT INTO execution_unit_steps VALUES('u2','step2','s2','t')")
        insert(conn, "conversation_facts", id="cf2", step_id="step2", session_id="s2", kind="prompt",
               role="user", content_preview_redacted="Review the next change", created_at="t", updated_at="t")
        insert(conn, "llm_calls", id="l2", step_id="step2", session_id="s2", input_tokens=8,
               output_tokens=5, raw_attrs_json=usage(8), created_at="t", updated_at="t")
        conn.execute("UPDATE llm_calls SET raw_attrs_json=? WHERE id='l'", (usage(8),))
        insert(conn, "rule_definitions", id="probe", version=1, category="workflow", title="Fixture",
               description="Fixture", created_at="t", updated_at="t")
        insert(conn, "observations", id="o", rule_id="probe", rule_version=1, scope_type="workspace",
               scope_id="w", category="workflow", title="Fixture", summary="Fixture",
               metric_name="context_outlier_sessions", metric_value=13, metric_unit="tokens",
               metric_direction="decrease", severity="low", rule_score=0.5, first_seen_at="t",
               last_seen_at="t", last_evaluated_at="t", fingerprint="fixture", created_at="t", updated_at="t")
        insert(conn, "workflow_candidates", id="c", observation_id="o", action_type="skill", title="Fixture",
               hypothesis="Fixture", scope="project", content_json="{}", target_metric="context_outlier_sessions",
               created_at="t", updated_at="t")
        insert(conn, "workflow_versions", id="v", candidate_id="c", version=1, content_json="{}",
               content_hash="fixture", created_at="t")
        insert(conn, "interventions", id="i", workflow_version_id="v", scope_type="workspace", scope_id="w",
               target_path="fixture", applied_hash="fixture", applied_content="", exposure_started_at="2026-01-03",
               created_at="t", updated_at="t")
        cohort = {"task_archetype_id": "review", "workspace_id": "w", "exposure_started_at": "2026-01-03",
                  "minimum_before_execution_units": 1, "minimum_after_execution_units": 1}
        insert(conn, "measurements", id="m", intervention_id="i", metric_name="context_outlier_sessions",
               cohort_json=json.dumps(cohort), measured_at="2026-02-03", created_at="t", updated_at="t")
        conn.commit()
    UserStateMigration(store.db_path, UserStateStore(action_store_path(store.db_path))).run()

    def publish(revision):
        with closing(connect_sqlite(store.db_path)) as conn:
            mark_snapshot(conn, ready=True)
        PublishedSnapshotStore(store.db_path, reserve_bytes=0).publish(evidence_revision=revision)

    publish("before-correction")
    store.configure(ProjectPolicy(project_root=root, agent="codex", model="test"))
    monkeypatch.setattr(ia, "invoke", lambda *_: (answer([0]), {}))
    ia.analyze(store, root, "all")
    assert store.read(root, "inferred")["comparisons"][0]["after"]["mean"] == 13
    monkeypatch.setattr(ia, "invoke", lambda *_: pytest.fail("unchanged intent must stay cached"))
    with closing(connect_sqlite(store.db_path)) as conn:
        conn.execute("UPDATE llm_calls SET input_tokens=80,raw_attrs_json=? WHERE id='l2'", (usage(80),))
        conn.commit()
    publish("after-correction")
    assert ia.analyze(store, root, "all")["unchanged"] == 2
    assert store.read(root, "inferred")["comparisons"][0]["after"]["mean"] == 85


def test_real_delivery_job_and_api(store, tmp_path):
    import time

    from fastapi.testclient import TestClient

    from reflect.backend_api import install_backend
    from reflect.backend_client import API_VERSION
    from reflect.backend_runtime import BackendJobRunner
    from reflect.dashboard_server import build_dashboard_app

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=store.db_path)
    install_backend(app, BackendJobRunner(store.db_path), token="test", port=8765)
    with TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        headers={"Authorization": "Bearer test", "X-Reflect-API-Version": str(API_VERSION)},
    ) as c:
        body = {"project_root": str(tmp_path)}
        assert c.put("/api/enrichment/project", json={**body, "agent": "codex"}).status_code == 422
        assert c.put("/api/enrichment/project", json=body).status_code == 200
        job = c.post("/api/enrichment/sync", json=body)
        assert job.status_code == 202
        for _ in range(150):
            data = c.get(job.json()["status_url"]).json()
            if data["state"] not in ["queued", "running"]:
                break
            time.sleep(0.1)
        assert data["state"] == "succeeded", data
        result = c.get("/api/enrichment/delivery", params=body).json()
        assert result["updated"] and result["provider"] is None and result["commits_total"] == 0


def test_comparison_keeps_roots_separate_and_excludes_other_versions(store, tmp_path, monkeypatch):
    from reflect.improvements.measurement import MeasurementService
    from reflect.improvements.workflow_roles import WorkflowEvidenceRepository

    with closing(connect_sqlite(store.db_path)) as conn:
        seed(conn, str(tmp_path))
        conn.execute("DROP TABLE measurements")
        conn.execute(
            "CREATE TABLE measurements(id,metric_name,cohort_json,intervention_id,measured_at)"
        )
        cohort = {
            "task_archetype_id": "review",
            "workspace_id": "w",
            "exposure_started_at": "2026-01-03",
            "minimum_before_execution_units": 1,
            "minimum_after_execution_units": 1,
        }
        conn.execute(
            "INSERT INTO measurements VALUES('m','metric',?,'i','2026-02-01')",
            (json.dumps(cohort),),
        )
        monkeypatch.setattr(
            WorkflowEvidenceRepository, "signals_for_execution_units", lambda *_args, **_kw: {}
        )
        monkeypatch.setattr(
            MeasurementService,
            "_execution_unit_metric_values",
            lambda self, metric, ids: dict.fromkeys(ids, 1),
        )

        def task(uid, root, day, generation="a"):
            return {
                "generation": generation,
                "unit": uid,
                "family": "review",
                "workspace": "w",
                "repo": None,
                "root_session": root,
                "started": day,
                "ended": day,
                "segments": [],
            }

        tasks = [
            task("1", "shared", "2026-01-01"),
            task("2", "shared", "2026-01-04"),
            task("3", "before", "2026-01-02"),
            task("4", "after", "2026-01-05", "b"),
        ]
        comparison = ia.compare(conn, tasks, "a")["comparisons"][0]
        assert comparison["state"] == "insufficient_data"
        assert comparison["before"]["units"] == ["3"]
        assert comparison["after"]["units"] == []
        tasks.append(task("5", "other", "2026-01-06"))
        assert ia.compare(conn, tasks, "a")["comparisons"][0]["state"] == "exploratory"


def test_branch_alone_does_not_allocate_usage(store, tmp_path):
    with closing(connect_sqlite(store.db_path)) as conn:
        seed(conn, str(tmp_path))
        conn.execute(
            "UPDATE steps SET raw_attrs_json=?", (json.dumps({"vcs.ref.head.name": "shared"}),)
        )
        changes = [
            {"branch": "shared", "url": str(i), "created": "2025-01-01", "commits": []}
            for i in (1, 2)
        ]
        attribute(conn, str(tmp_path), changes, [], "2025-01-01")
        for item in changes:
            assert not item["links"] and item["calls"] == 0
            assert item["hints"][0]["confidence"] == "possible"


def test_zero_budget_no_invocations_and_no_auto_backfill(store, tmp_path, monkeypatch):
    from reflect.jobs import JobRegistry

    jobs = JobRegistry(tmp_path / "jobs.db")
    jobs.initialize()
    policy = ProjectPolicy(project_root=str(tmp_path), agent="codex", model="test", daily_budget=0)
    store.configure(policy)
    store.schedule(jobs)
    assert not jobs.list()
    monkeypatch.setattr(ia, "invoke", lambda *_: pytest.fail("no model calls"))
    assert ia.interpret(store, policy, [["ref", "user", "task"]], "v1") is None
    store.configure(policy.model_copy(update={"daily_budget": 1}))
    store.schedule(jobs)
    store.schedule(jobs)
    assert len(jobs.list()) == 1
    assert jobs.queued(agent=True).arguments["period"] == "new"
    assert jobs.queued(agent=False) is None


def test_pilot_deadline_is_utc_and_rejects_queued_calls(store, tmp_path, monkeypatch):
    from reflect import enrichment

    policy = ProjectPolicy(project_root=str(tmp_path), agent="codex", model="test", pilot_days=7)
    monkeypatch.setattr(enrichment, "now", lambda: "2026-01-01T22:00:00+00:00")
    store.configure(policy)
    assert policy.deadline(store.policy(str(tmp_path))[1]) == "2026-01-08"
    monkeypatch.setattr(enrichment, "now", lambda: "2026-01-08T00:00:00+00:00")
    monkeypatch.setattr(ia, "invoke", lambda *_: pytest.fail("expired pilot invoked"))
    assert ia.interpret(store, policy, [["s", "user", "review"]], "v1") is None
    assert store.read(str(tmp_path), "intent")["paused"]


def test_pilot_sampling_and_privacy(monkeypatch):
    monkeypatch.setattr(ia, "independent_session", lambda _, sid: sid.split("-")[0])
    tasks = [{"session": s} for s in ["root", "root-child", "other"]]
    assert ia.sample_order(None, tasks, {}) == [tasks[0], tasks[2], tasks[1]]
    assert ia.task_revision("a", {"unit": 1, "updated": 2}) == ia.task_revision("a", {"unit": 1, "updated": 3})
    username = "exampleuser"
    assert username not in ia.redact(f"file:///Users/{username}/project")
    assert username not in ia.redact(rf"C:\Users\{username}\project")


def test_pilot_discovers_explicit_attempts_only(store, tmp_path, monkeypatch):
    from reflect import delivery

    monkeypatch.setattr(delivery, "git", lambda *_: "git@github.com:example/project.git")
    policy = ProjectPolicy(project_root=str(tmp_path), discover_hosts=["github.com","git.example.org"])
    with closing(connect_sqlite(store.db_path)) as conn:
        seed(conn, str(tmp_path))
        for i, repo in enumerate(["123","group/project","../project","https://other.example/project","group/project"]):
            raw = json.dumps({"repository":repo, "provider":"gitlab","state":"attempted","observed_at":"2026-01-01"})
            conn.execute("""INSERT INTO evidence(id,step_id,session_id,kind,raw_json,created_at,updated_at)
                VALUES(?,'step','s','vcs_operation',?,'t','t')""",(str(i),raw))
        assert set(delivery.repository_targets(conn,policy,"2025-01-01")) == {
            ("github.com","example/project"),("git.example.org","123"),("git.example.org","group/project")}


def test_provider_outage_retains_dated_report(store, tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from reflect import delivery

    root = str(tmp_path.resolve())
    store.configure(ProjectPolicy(project_root=root, discover_hosts=["git.example.org"]))
    app = SimpleNamespace(
        publications=SimpleNamespace(current=lambda: True),
        read=lambda: nullcontext(SimpleNamespace(conn=None)),
    )
    monkeypatch.setattr(delivery, "ReflectApplication", lambda _: app)
    monkeypatch.setattr(delivery, "history", lambda *_: [])
    monkeypatch.setattr(delivery, "attribute", lambda *_: None)
    monkeypatch.setattr(delivery, "repository_targets", lambda *_: [("git.example.org", "a/b")])
    monkeypatch.setattr(Provider, "get", lambda *_: (_ for _ in ()).throw(ValueError()))
    store.save(root, "delivery", {
        "provider": "discovered", "changes": [{"repository": "git.example.org/a/b"}], "commits": [],
    })
    stamp = store.read(root, "delivery")["updated"]
    for _ in range(2):
        result = delivery.sync(store, root)
        assert result["retained_from"] == stamp
        assert result["changes"] == 1
        assert result["coverage"]["unavailable_hosts"] == ["git.example.org"]


def test_expired_delivery_job_preserves_saved_report(store, tmp_path, monkeypatch):
    from reflect import delivery, enrichment

    root = str(tmp_path)
    monkeypatch.setattr(enrichment, "now", lambda: "2026-01-01T22:00:00+00:00")
    store.configure(ProjectPolicy(project_root=root, pilot_days=7, discover_hosts=["git.example.org"]))
    store.save(root, "delivery", {"provider": "discovered", "changes": [{"repository": "git.example.org/a/b"}], "commits": []})
    previous = store.read(root, "delivery")
    monkeypatch.setattr(enrichment, "now", lambda: "2026-01-08T00:00:00+00:00")
    monkeypatch.setattr(delivery, "history", lambda *_: [])
    assert delivery.sync(store, root).get("paused") is True
    assert store.read(root, "delivery") == previous


def test_delivery_policy_change_during_sync_does_not_publish(store, tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from reflect import delivery

    root = str(tmp_path)
    policy = ProjectPolicy(project_root=root, discover_hosts=["git.example.org"])
    store.configure(policy)
    store.save(root, "delivery", {"provider": "discovered", "changes": [{"repository": "git.example.org/a/b"}], "commits": []})
    previous = store.read(root, "delivery")
    app = SimpleNamespace(publications=SimpleNamespace(current=lambda: True),
                          read=lambda: nullcontext(SimpleNamespace(conn=None)))
    monkeypatch.setattr(delivery, "ReflectApplication", lambda _: app)
    monkeypatch.setattr(delivery, "history", lambda *_: [])
    monkeypatch.setattr(delivery, "repository_targets", lambda *_: [("git.example.org", "a/b")])

    def changed(*_):
        store.configure(policy.model_copy(update={"daily_budget": 0}))
        return [], {}

    monkeypatch.setattr(delivery, "sync_targets", changed)
    monkeypatch.setattr(delivery, "attribute", lambda *_: None)
    assert delivery.sync(store, root).get("paused") is True
    assert store.read(root, "delivery") == previous


@pytest.mark.parametrize("column", ["content_preview_redacted", "content_hash"])
def test_changed_request_with_unmodified_digest_retires_cached_proposals(
    store, tmp_path, monkeypatch, column
):
    from reflect.backend_runtime import action_store_path
    from reflect.store.snapshots import PublishedSnapshotStore
    from reflect.store.sqlite import mark_snapshot
    from reflect.store.user_state import UserStateStore
    from reflect.store.user_state_migration import UserStateMigration

    root = str(tmp_path)
    with closing(connect_sqlite(store.db_path)) as conn:
        seed(conn, root)
    UserStateMigration(store.db_path, UserStateStore(action_store_path(store.db_path))).run()

    def publish(revision):
        with closing(connect_sqlite(store.db_path)) as conn:
            mark_snapshot(conn, ready=True)
        PublishedSnapshotStore(store.db_path, reserve_bytes=0).publish(evidence_revision=revision)

    publish("original")
    store.configure(ProjectPolicy(project_root=root, agent="codex", model="test"))
    response = answer([0])
    response.observations = [{"choice": 3}]
    monkeypatch.setattr(ia, "invoke", lambda *_: (response, {}))
    ia.analyze(store, root, "all")
    assert store.read(root, "inferred")["decision_coverage"]["rejected"] == 1
    monkeypatch.setattr(ia, "invoke", lambda *_: pytest.fail("refresh should be local"))
    monkeypatch.setattr(ia.decisions, "VALIDATOR_VERSION", ia.decisions.VALIDATOR_VERSION + 1)
    ia.analyze(store, root, "all")
    assert (
        store.read(root, "inferred")["decision_coverage"]["validator"]
        == ia.decisions.VALIDATOR_VERSION
    )
    assert store.read(root, "intent")["calls_today"] == 1
    with closing(connect_sqlite(store.db_path)) as conn:
        conn.execute(f"UPDATE conversation_facts SET {column}='Edited request'")
        conn.commit()
    publish("changed")
    ia.analyze(store, root, "all")
    report = store.read(root, "inferred")
    assert report["decision_coverage"]["stale_sources"] == 1
    assert not store.read(root, "intent")["tasks"]
    with store.open() as db:
        assert not db.execute("SELECT 1 FROM chunks").fetchone()


def seed_decision_sessions(store, root, count, procedure):
    from test_decision_discovery import sample

    from reflect import decision_pilot as dp
    from reflect.backend_runtime import action_store_path
    from reflect.store.snapshots import PublishedSnapshotStore
    from reflect.store.sqlite import mark_snapshot
    from reflect.store.user_state import UserStateStore
    from reflect.store.user_state_migration import UserStateMigration

    with closing(connect_sqlite(store.db_path)) as conn:
        migrate(conn)
        conn.execute(
            "INSERT INTO repos(id,full_name,created_at,updated_at) VALUES('r','org/repo','t','t')"
        )
        conn.execute(
            """INSERT INTO workspaces(id,root_path,path_hash,label,source_key,repo_id,created_at,updated_at)
                      VALUES('w',?,'h','label','test','r','t','t')""",
            (root,),
        )
        for i in range(count):
            start = f"2026-01-{i + 1:02d}"
            task, packet, _ = sample(i, correction=i != 2)
            uid, sid = task["unit"], task["session"]
            conn.execute(
                """INSERT INTO sessions(id,workspace_id,started_at,ended_at,status,created_at,updated_at)
                          VALUES(?,'w',?,?,'completed','t','t')""",
                (sid, start, start),
            )
            conn.execute(
                """INSERT INTO execution_units(id,session_id,source,workspace_id,started_at,ended_at,
                          status,boundary_json,created_at,updated_at) VALUES(?,?,'test','w',?,?,'completed',?,'t','t')""",
                (
                    uid,
                    sid,
                    start, start,
                    json.dumps(
                        {"assessment": {"input_digest": task["evidence"], "boundary": "closed"}}
                    ),
                ),
            )
            for seq, (ref, role, text) in enumerate(packet, 1):
                conn.execute(
                    """INSERT INTO steps(id,session_id,seq,type,started_at,status,created_at,updated_at)
                             VALUES(?,?,?,'prompt','2026-01-01','ok','t','t')""",
                    (ref, sid, seq),
                )
                conn.execute("INSERT INTO execution_unit_steps VALUES(?,?,?,'t')", (uid, ref, sid))
                conn.execute(
                    """INSERT INTO conversation_facts(id,step_id,session_id,kind,role,
                               content_preview_redacted,created_at,updated_at)
                               VALUES(?,?,?,'prompt',?,?,'t','t')""",
                    (ref, ref, sid, role, text),
                )
            if procedure:
                conn.execute(
                    """INSERT INTO tool_calls(id,step_id,session_id,tool_name,status,
                                input_preview_redacted,created_at,updated_at) VALUES(?,?,?,'Read','ok',?,'t','t')""",
                    (f"tool{i}", ref, sid, json.dumps({"file_path": "schema.sql"})),
                )
        conn.commit()
        assert bool(dp.signatures(conn, ["u0", "u1", "u2"])) == procedure
    UserStateMigration(store.db_path, UserStateStore(action_store_path(store.db_path))).run()
    with closing(connect_sqlite(store.db_path)) as conn:
        mark_snapshot(conn, ready=True)
    PublishedSnapshotStore(store.db_path, reserve_bytes=0).publish(evidence_revision="initial")
    store.configure(ProjectPolicy(project_root=root, agent="codex", model="test", daily_budget=3))


@pytest.mark.parametrize("procedure", [False, True])
def test_ordinary_suggestions_need_observed_procedures(store, tmp_path, monkeypatch, procedure):
    from test_decision_discovery import sample

    root = str(tmp_path)
    seed_decision_sessions(store, root, 3, procedure)
    calls = []

    def fake(policy, packet):
        calls.append(packet)
        response = answer([0])
        i = int(packet[0][2][-1])
        response.observations = [sample(i, correction=i != 2)[2]]
        return response, {"input_tokens": 12}

    monkeypatch.setattr(ia, "invoke", fake)
    for _ in range(2):
        ia.analyze(store, root, "all")
        report = store.decisions(root, store.read(root, "inferred"))
        assert len(calls) == 3
        assert report["decision_coverage"]["accepted"] == 3
        assert len(report["decision_suggestions"]) == int(procedure)
        if procedure:
            (card,) = report["decision_suggestions"]
            assert card["roots"] == 3 and card["corrections"] == 2
        monkeypatch.setattr(ia.decisions, "VALIDATOR_VERSION", ia.decisions.VALIDATOR_VERSION + 1)
        assert not store.decisions(root, store.read(root, "inferred"))["decision_suggestions"]
        if procedure:
            with pytest.raises(ValueError):
                store.feedback(root, card["id"], card["revision"], "useful")


def test_pilot_reopens_publication_before_saving_returned_evidence(store, tmp_path, monkeypatch):
    from reflect import decision_pilot as dp
    from reflect.store.snapshots import PublishedSnapshotStore
    from reflect.store.sqlite import mark_snapshot

    root = str(tmp_path)
    seed_decision_sessions(store, root, 12, True)
    run = dp.Pilot(store, root)
    token = run.preview()["preview_id"]

    def invoke(policy, packet, **kwargs):
        # Keep the visible excerpt and execution digest unchanged.
        with closing(connect_sqlite(store.db_path)) as conn:
            conn.execute("UPDATE conversation_facts SET content_hash='replacement' WHERE id='r0'")
            conn.commit()
            mark_snapshot(conn, ready=True)
        PublishedSnapshotStore(store.db_path, reserve_bytes=0).publish(
            evidence_revision="replacement"
        )
        return dp.Proposals(observations=[]), {"input_tokens": 20}

    monkeypatch.setattr(ia, "invoke", invoke)
    with pytest.raises(ValueError, match="No retry"):
        run.analyze(token)
    assert run.review()["stage"] == "failed"
    assert store.read(root, "intent")["calls_today"] == 1
    assert "audit" not in store.read(root, dp.KIND)
