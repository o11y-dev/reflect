"""Delivery follows confirmed operation targets across primary session projects."""

import json
from contextlib import closing

import pytest
from test_enrichment import seed

from reflect.delivery import attribute
from reflect.store.sqlite import connect_sqlite

A, B = "/fixture/repo-a", "/fixture/repo-b"
SHA_A, SHA_B = "a" * 40, "b" * 40
URL_A, URL_B = "https://git.example/team/a/pull/1", "https://git.example/team/b/pull/1"


@pytest.fixture
def conn(tmp_path):
    with closing(connect_sqlite(tmp_path / "delivery.db")) as db:
        seed(db, A)
        db.execute("UPDATE llm_calls SET estimated_cost_usd=0.125 WHERE id='l'")
        yield db


def receipt(conn, eid, repository, sha, *, url=None, state="confirmed", at="2026-01-01T13:00:00Z"):
    conn.execute(
        """INSERT INTO evidence(id,step_id,session_id,kind,raw_json,created_at,updated_at)
        VALUES(?,'step','s','vcs_operation',?,'t','t')""",
        (eid, json.dumps({"state": state, "operation": "create" if url else "commit",
                         "repository": repository, "artifact_key": repository + "@" + sha,
                         "artifact_url": url, "observed_at": at})),
    )


def test_confirmed_commit_links_to_its_repository_outside_the_primary_project(conn):
    receipt(conn, "b", B, SHA_B)
    changes, commits = [{"url": URL_B, "commits": [SHA_B]}], [{"sha": SHA_B}]
    assert attribute(conn, B, changes, commits, "2025-01-01") == 0
    assert len(commits[0]["links"]) == len(changes[0]["links"]) == 1
    assert changes[0]["links"][0]["session"] == "s"
    assert changes[0]["tokens"] == 13
    assert changes[0]["estimated_usd"] == pytest.approx(0.125)


def test_exact_provider_receipt_links_without_primary_workspace_membership(conn):
    receipt(conn, "provider-b", "git.example/team/b", SHA_B, url=URL_B)
    changes = [{"url": URL_B, "commits": []}]
    assert attribute(conn, B, changes, [], "2025-01-01") == 0
    assert len(changes[0]["links"]) == 1
    assert changes[0]["tokens"] == 13


def test_shared_execution_is_not_allocated_again_in_separate_repository_reports(conn):
    receipt(conn, "a", A, SHA_A)
    receipt(conn, "b", B, SHA_B)
    totals = []
    for root, sha, url in [(A, SHA_A, URL_A), (B, SHA_B, URL_B)]:
        changes = [{"url": url, "commits": [sha]}]
        assert attribute(conn, root, changes, [{"sha": sha}], "2025-01-01") == 13
        assert len(changes[0]["links"]) == 1
        totals.append((changes[0]["tokens"], changes[0]["estimated_usd"]))
    assert totals == [(0, 0.0), (0, 0.0)]


def test_shared_ownership_is_checked_outside_the_report_window(conn):
    receipt(conn, "earlier-a", A, SHA_A, at="2026-01-01T08:00:00Z")
    receipt(conn, "later-b", B, SHA_B)
    changes = [{"url": URL_B, "commits": [SHA_B]}]
    assert attribute(conn, B, changes, [{"sha": SHA_B}], "2026-01-01T12:00:00Z") == 13
    assert changes[0]["tokens"] == 0


def test_same_sha_in_another_repository_does_not_establish_a_link(conn):
    receipt(conn, "foreign", B, SHA_A)
    changes, commits = [{"url": URL_A, "commits": [SHA_A]}], [{"sha": SHA_A}]
    assert attribute(conn, A, changes, commits, "2025-01-01") == 0
    assert not commits[0].get("links") and not changes[0]["links"]
    assert changes[0]["tokens"] == 0


def test_unconfirmed_foreign_operation_does_not_poison_confirmed_allocation(conn):
    receipt(conn, "own", A, SHA_A)
    receipt(conn, "attempted", B, SHA_B, state="attempted")
    changes = [{"url": URL_A, "commits": [SHA_A]}]
    assert attribute(conn, A, changes, [{"sha": SHA_A}], "2025-01-01") == 0
    assert changes[0]["tokens"] == 13


def test_receipt_selection_uses_repository_and_url_indexes_before_joining_sessions(conn):
    receipt(conn, "provider-b", B, SHA_B, url=URL_B)
    statements = []
    conn.set_trace_callback(statements.append)
    attribute(conn, B, [{"url": URL_B, "commits": []}], [], "2025-01-01")
    conn.set_trace_callback(None)
    query = next(sql for sql in statements if sql.lstrip().startswith("WITH selected AS"))
    plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + query)]
    assert any("idx_evidence_vcs_repository_time" in item and "SEARCH" in item for item in plan), plan
    assert any("idx_evidence_vcs_url_time" in item and "SEARCH" in item for item in plan), plan
    assert any("kind=? AND session_id=?" in item for item in plan), plan
    assert "SCAN e" not in plan, plan


def test_preupgrade_publication_remains_readable_before_new_indexes_are_published(conn):
    conn.execute("DROP INDEX idx_evidence_vcs_repository_time")
    conn.execute("DROP INDEX idx_evidence_vcs_url_time")
    receipt(conn, "provider-b", B, SHA_B, url=URL_B)
    changes = [{"url": URL_B, "commits": []}]
    assert attribute(conn, B, changes, [], "2025-01-01") == 0
    assert len(changes[0]["links"]) == 1
    assert changes[0]["tokens"] == 13
