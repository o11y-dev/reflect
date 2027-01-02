"""Exercise Sessions navigation in the installed dashboard."""
import re
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright


def test_installed_sessions(dashboard):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(timezone_id="UTC", locale="en-US")
        page.clock.set_fixed_time(datetime(2026, 2, 4, 12, tzinfo=UTC))
        page.route("https://**", lambda route: route.abort())
        # Observe the opening render before allowing the dashboard's first real status poll.
        held_status = []
        page.route("**/api/status", lambda route: held_status.append(route), times=1)
        with page.expect_response(
            lambda response: urlsplit(response.url).path == "/api/data"
        ) as first:
            page.goto(f"{dashboard}/?tab=sessions&agents=codex&range=all")
        assert first.value.headers["x-reflect-publication"] == "stale"
        heading = page.locator("#sb-list-head")
        expect(heading).to_contain_text("cached sessions")
        ledger = page.locator("#sb-list")
        resumed = ledger.get_by_role("button", name="Resumed conversation", exact=True)
        expect(resumed).to_have_count(0)
        held_status[0].continue_()

        expect(heading).to_have_text("Showing 50 of 59 sessions", timeout=30_000)
        first_row = ledger.get_by_role("row").nth(1)
        expect(first_row.get_by_role("button", name="Resumed conversation")).to_be_visible()
        expect(first_row.get_by_role("cell", name=re.compile(r"^Today,"))).to_be_visible()
        expect(page.locator('#sb-agent-pills [data-agent="codex"]')).to_have_attribute(
            "aria-pressed", "true"
        )
        assert parse_qs(urlsplit(page.url).query)["agents"] == ["codex"]
        expect(ledger.get_by_text("Other agent conversation")).to_have_count(0)

        parent = ledger.get_by_role("row", name=re.compile("Original investigation"))
        child = ledger.get_by_role("button", name="Reviewer · Finch")
        expect(parent).to_contain_text("Parent shown for context")
        expect(child).to_have_count(0)
        parent.get_by_role("button", name=re.compile("Show 1 child session")).click()
        expect(
            parent.locator("xpath=following-sibling::tr[1]").get_by_role(
                "button", name="Reviewer · Finch"
            )
        ).to_be_visible()
        parent.get_by_role("button", name=re.compile("Hide 1 child session")).click()
        expect(child).to_have_count(0)

        transports = ledger.locator("details").filter(has_text="Tool transport traces (1)")
        trace = transports.locator('[data-session-id="transport-12345678"]')
        expect(trace).to_be_hidden()
        transports.locator("summary").click()
        expect(trace).to_have_text("Codex tool transport")
        expect(trace).to_be_visible()
        parent.get_by_role("button", name="Original investigation", exact=True).click()
        expect(page.locator("#sb-detail .sb-detail-title")).to_have_text("Original investigation")
        expect(page.locator("#sb-detail .sb-detail-sid")).to_have_text("parent")
        browser.close()


def test_explore_selected_session_command_results(dashboard):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(timezone_id="UTC")
        page.route("https://**", lambda route: route.abort())
        page.goto(f"{dashboard}/?tab=explore&view=usage&range=7d&session=parent&skill_view=installed")
        expect(page.locator("#measurement-scope")).to_contain_text("Selected session", timeout=30_000)
        page.locator("#tab-button-sessions").click()
        page.locator('#sb-detail [data-tab="execution"]').click(timeout=30_000)
        section = page.locator("#sb-detail .tool-inventory-section").filter(
            has=page.get_by_role("heading", name="Invocations", exact=True)
        )
        expect(section).to_contain_text("1 top-level call · 3 child calls")
        section.locator(":scope > details > summary").click()
        children = section.locator(".invocation-children details")
        expect(children).to_have_count(3)
        expected = (
            ("pytest", "Succeeded", "tests passed", "Exit code 0"),
            ("ruff check .", "Failed", "lint error", "Exit code 2"),
            ("npm test", "Outcome unknown", "Result not captured", "Exit code unknown"),
        )
        for i, (command, status, result, exit_code) in enumerate(expected):
            child = children.nth(i)
            summary = child.locator("summary")
            expect(summary).to_contain_text(status)
            summary.click()
            expect(child).to_contain_text(command)
            expect(child).to_contain_text(result)
            expect(child).to_contain_text(exit_code)
        browser.close()
