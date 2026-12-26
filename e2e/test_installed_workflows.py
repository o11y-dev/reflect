"""Guard workflow visibility and on-demand reads through the packaged browser."""

from urllib.parse import urlsplit

import httpx
from playwright.sync_api import expect, sync_playwright

from reflect.backend_client import API_VERSION

INVENTORIES = {f"/api/{name}" for name in ("workflows", "impact", "findings", "loops", "skills", "rules")}


def test_workflow_load_recovery_and_navigation(dashboard):
    slug = "review-package-changes"
    with httpx.Client(base_url=dashboard, trust_env=False, headers={"X-Reflect-API-Version": str(API_VERSION)}) as client:
        client.get("/").raise_for_status()
        created = client.post("/api/workflows", json={"content": {
            "slug": slug, "description": "Review package changes",
            "steps": ["Read the diff", "Run the package tests"],
        }})
        created.raise_for_status()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route("https://**", lambda route: route.abort())
        reads = []
        page.on("request", lambda request: reads.append(urlsplit(request.url).path))
        with page.expect_response(lambda response: urlsplit(response.url).path == '/api/status'):
            page.goto(f"{dashboard}/?tab=sessions&agents=codex&range=all")
        expect(page.locator("#sb-list-head")).to_have_text("Showing 50 of 59 sessions", timeout=30_000)
        assert [path for path in reads if path in INVENTORIES] == []

        # After the initial publication handshake, exercise manual retry
        # independently of status polling that can automatically recover it.
        status_reads = []
        page.route('**/api/status', lambda route: status_reads.append(route))

        # Hold the first read so loading and failure are observable without timing sleeps.
        held = []
        page.route("**/api/workflows", lambda route: held.append(route), times=1)
        with page.expect_response(lambda response: urlsplit(response.url).path == "/api/impact"):
            page.get_by_role("tab", name="Workflows", exact=True).click()
        page.locator("#workflow-status-filter").select_option("all")
        summary = page.locator("#workflow-filter-summary")
        expect(summary).to_have_text("Loading workflows…")
        assert len(held) == 1
        held.pop().abort()
        expect(summary).to_have_text("Workflow count unavailable")
        page.locator("#tab-workflows").get_by_role("button", name="Retry", exact=True).click()
        expect(summary).to_have_text("Showing 1 of 1 matching workflows")
        row = page.locator("#workflow-ledger tr.analysis-summary")
        expect(row).to_have_count(1)
        expect(row).to_contain_text(slug)
        assert sorted(path for path in reads if path in INVENTORIES) == [
            "/api/impact", "/api/workflows", "/api/workflows",
        ]

        reads.clear()
        page.get_by_role("tab", name="Impact", exact=True).click()
        page.get_by_role("tab", name="Workflows", exact=True).click()
        expect(row).to_be_visible()
        with page.expect_response(lambda response: urlsplit(response.url).path == "/api/skills"):
            page.get_by_role("tab", name="Skills", exact=True).click()
        assert [path for path in reads if path in INVENTORIES] == ["/api/skills"]

        page.goto(f"{dashboard}/?tab=workflows&workflow_status=all")
        expect(summary).to_have_text("Showing 1 of 1 matching workflows", timeout=30_000)
        expect(row).to_contain_text(slug)
        browser.close()
