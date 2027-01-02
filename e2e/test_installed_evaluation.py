"""The installed wheel contains runnable cases and a self-contained team report."""

import json
import os
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def cli(*args):
    result = subprocess.run(
        [sys.executable, "-I", "-m", "reflect.core", "evaluate", *map(str, args)],
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_installed_evaluation_demo_and_responsive_report(tmp_path):
    package = Path(distribution("o11y-reflect").locate_file("reflect"))
    assert "site-packages" in package.parts
    catalog = cli("list")
    assert all(
        case in catalog
        for case in (
            "retry-recovery",
            "repository-navigation",
            "change-verification",
            "security-regression",
            "team-handoff",
            "no-change",
        )
    )
    experiment = tmp_path / "demo"
    cli("demo", "--output", experiment)
    report = json.loads((experiment / "report.json").read_text())
    assert report["mode"] == "demo" and report["pairs"]["both_accepted"] == 6
    assert report["pairs"]["complete"] == 6
    assert all(
        v["usage_known"] == 0 and v["total_cost_usd"] is None for v in report["variants"].values()
    )
    for fmt, suffix in (("html", "html"), ("markdown", "md"), ("json", "json")):
        portable = tmp_path / f"portable.{suffix}"
        cli("report", experiment, "--format", fmt, "--output", portable)
        text = portable.read_text()
        assert (
            str(tmp_path) not in text and "stdin.txt" not in text and "reference.json" not in text
        )
    errors, requests = [], []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        for label, width, height in (("desktop", 1440, 1000), ("mobile", 390, 844)):
            page.set_viewport_size({"width": width, "height": height})
            page.goto((tmp_path / "portable.html").as_uri())
            expect(
                page.get_by_role("heading", name="Does guidance help your work?")
            ).to_be_visible()
            expect(page.get_by_text("DEMO / SIMULATION:", exact=False)).to_be_visible()
            assert page.locator("tbody tr").count() == 14
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            region = page.get_by_role("region", name="Evaluation results")
            assert region.evaluate("e => e.scrollWidth >= e.clientWidth")
            if artifact_dir := os.environ.get("REFLECT_E2E_ARTIFACTS"):
                Path(artifact_dir).mkdir(parents=True, exist_ok=True)
                page.screenshot(
                    path=str(Path(artifact_dir) / f"evaluation-{label}.png"), full_page=True
                )
        assert not errors
        assert not any(url.startswith(("http:", "https:")) for url in requests)
        browser.close()
