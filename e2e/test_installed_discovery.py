"""Exercise the installed UI, worker subprocess and CLI on synthetic captured work."""

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from reflect.application import ReflectApplication
from reflect.backend_client import API_VERSION
from reflect.improvements.skills import SkillRegistryService
from reflect.store.invocations import refresh_invocations
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.store.sqlite import connect_sqlite


def test_discover_wrapped_check_and_review_with_cli(tmp_path, monkeypatch, request):
    project = tmp_path / "sample-project"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    binaries = tmp_path / "bin"
    binaries.mkdir()
    author = binaries / "codex"
    author.write_text(
        f"#!{sys.executable}\n"
        + """
import json,sys
assert sys.argv[1:3] == ["exec", "--json"]
packet = json.loads(sys.argv[-1].split("Evidence JSON (authoritative):\\n")[-1])
lead = packet["actionable_leads"][0]
drafts = [{"name":"check-package-edit","description":"Check edited package files",
    "content":"# Check package edits\\nRun the package test after editing.",
    "steps":["Review the changed package","Run its test and inspect the exit code"],
    "evidence":{"lead_id":lead["id"],"session_ids":[lead["session_id"]],
    "invocation_ids":[x["id"] for x in lead["invocations"]]}}]
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":json.dumps(drafts)}}))
print(json.dumps({"type":"turn.completed","usage":{"input_tokens":120,"cached_input_tokens":20,"output_tokens":3}}))
"""
    )
    author.chmod(0o700)
    (binaries / "claude").symlink_to(author)
    monkeypatch.setenv("PATH", str(binaries) + ":/usr/bin:/bin")
    # The dashboard fixture inherits the isolated harness PATH on startup.
    url = request.getfixturevalue("dashboard")
    db = tmp_path / "reflect.db"
    conn = connect_sqlite(db)
    at = "2026-02-04T10:00:00Z"
    conn.execute(
        "INSERT INTO workspaces(id,root_path,path_hash,label,source_key,confidence,raw_json,created_at,updated_at) VALUES ('sample',?,'h','sample','test',1,'{}',?,?)",
        (str(project), at, at),
    )
    conn.execute("UPDATE sessions SET workspace_id='sample' WHERE id='resumed'")
    for i, (name, arguments, output) in enumerate(
        [
            ("Edit", json.dumps({"path": "src/package.py"}), '{"isError":false}'),
            (
                "exec",
                'text(await tools.exec_command({cmd:"pytest tests/test_package.py"}));',
                '{"exit_code":0}',
            ),
        ]
    ):
        step = f"fixture-step-{i}"
        conn.execute(
            "INSERT INTO steps(id,session_id,seq,type,status,started_at,created_at,updated_at) VALUES (?,'resumed',?,'tool_call','ok',?,?,?)",
            (step, i + 2, at, at, at),
        )
        conn.execute(
            "INSERT INTO tool_calls(id,step_id,session_id,tool_name,status,input_hash,input_preview_redacted,output_preview_redacted,created_at,updated_at) VALUES (?,?,'resumed',?,'ok',?,?,?,?,?)",
            (f"fixture-call-{i}", step, name, f"h{i}", arguments, output, at, at),
        )
    refresh_invocations(conn, {"resumed"})
    conn.commit()
    conn.close()
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision="wrapped-check")
    installed_root = project / ".agents" / "skills"
    for name, description in (
        ("audit-config", "Compare configuration changes against repository defaults."),
        ("verify-release", "Check the release notes and packaged files before publishing."),
    ):
        package = installed_root / name / "SKILL.md"
        package.parent.mkdir(parents=True)
        package.write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n")
    with ReflectApplication(db).state_action() as service:
        SkillRegistryService(service.conn, initialize_schema=False).sync_paths([installed_root])

    cli = Path(sys.executable).with_name("reflect")

    def run(*args):
        proc = subprocess.run(
            [cli, "skills", *args, "--db-path", db],
            cwd=project,
            env={**os.environ, "HOME": str(tmp_path)},
            capture_output=True,
            text=True,
            timeout=90,
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        return proc.stdout

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.route("https://**", lambda route: route.abort())
        page.goto(url + "/?tab=skills")
        page.get_by_role("button", name="Discover skills", exact=True).click()
        picker = page.get_by_role("combobox", name="Agent CLI")
        expect(picker).to_be_enabled()
        picker.select_option("claude")
        picker.select_option("codex")
        expect(page.locator("#skill-discovery-run")).to_be_disabled()
        page.locator("#skill-discovery-project").fill(str(project))
        page.locator("#skill-discovery-project").press("Tab")
        page.locator("#skill-discovery-period").select_option("all")
        expect(picker).to_have_value("codex")
        page.locator("#skill-discovery-run").click()
        history = page.locator("#skill-discovery-job summary")
        expect(history).to_contain_text("1 new suggestion", timeout=45_000)
        expect(page.locator("#skill-discovery-form")).to_be_hidden()
        history.click()
        expect(page.get_by_text("120 input tokens", exact=False)).to_be_visible()
        history.click()
        jobs = page.request.get(url + "/api/jobs?kind=skill_discovery", headers={"X-Reflect-API-Version": str(API_VERSION)}).json()["jobs"]
        assert jobs[0]["result"]["authoring_usage"] == {
            "status": "reported", "provenance": "codex_jsonl", "input_tokens": 120,
            "cached_input_tokens": 20, "output_tokens": 3,
        }
        candidate_id = jobs[0]["result"]["drafts"][0]["candidate_id"]
        registry = page.locator("#skill-registry")
        row = registry.get_by_role("row").filter(
            has=page.get_by_role("button", name="Review suggestion", exact=True)
        )
        expect(row).to_have_count(1)
        expect(row).to_contain_text("Check Package Edit")

        scopes = page.locator("#skill-scope-controls")
        suggestions = scopes.locator("[data-skill-view=suggestions]")
        installed = registry.get_by_role("button", name="Audit Config", exact=True)
        expect(installed).to_be_visible()
        order = page.locator("#skill-order")
        names = registry.get_by_role("rowheader")
        expect(names).to_contain_text(["Check Package Edit", "Audit Config", "Verify Release"])
        order.select_option("name")
        expect(names).to_contain_text(["Audit Config", "Check Package Edit", "Verify Release"])

        scopes.locator("[data-skill-view=installed]").click()
        expect(row).to_have_count(0)
        expect(installed).to_be_visible()
        suggestions.click()
        expect(row).to_have_count(1)
        expect(installed).to_have_count(0)
        page.reload()
        expect(suggestions).to_have_attribute("aria-pressed", "true")
        expect(order).to_have_value("name")
        expect(row).to_have_count(1)
        filters = parse_qs(urlsplit(page.url).query)
        assert filters["skill_view"] == ["suggestions"]
        assert filters["skill_sort"] == ["name"]

        evidence_path = f"/api/workflows/{candidate_id}/evidence"
        with page.expect_response(
            lambda response: urlsplit(response.url).path == evidence_path and response.ok
        ):
            row.get_by_role("button", name="Review suggestion", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_role("heading", name="Check Package Edit", exact=True)).to_be_visible()
        expect(dialog.get_by_text("Why this was suggested", exact=True)).to_be_visible()
        browser.close()

    result = json.loads(run("discover", "--agent", "codex", "--period", "all", "--json"))
    outcome = result.get("result", result)
    assert outcome["already_known"] and outcome["prompt_bytes"] == 0
    assert outcome["authoring_usage"] == {"status": "not_invoked"}
    skill_id = outcome["already_known"][0]["skill_id"]
    assert "fixture-call-1" in run("show", skill_id, "--json")
    assert "SKILL.md" in run("preview", skill_id)
    run("apply", skill_id)
    assert (installed_root / "check-package-edit" / "SKILL.md").is_file()
