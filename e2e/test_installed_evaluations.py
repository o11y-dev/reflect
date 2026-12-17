"""Installed desktop/mobile controlled results share durable CLI/API evidence."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from reflect.backend_client import API_VERSION


@pytest.mark.parametrize("width,height", [(1440, 1000), (390, 844)])
def test_controlled_evaluation_run_and_inspection(dashboard, tmp_path, width, height):
    db = tmp_path / "reflect.db"
    created = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "from reflect.core import main; main()",
            "evaluate",
            "plan",
            "--save",
            "--demo",
            "--scenario",
            "no-change",
            "--db-path",
            str(db),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
        cwd=tmp_path,
    )
    identity = json.loads(created.stdout)["id"]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": height})
        page.goto(dashboard + "/?tab=impact&range=all")
        section = page.locator("#impact-controlled-evaluations")
        expect(section.get_by_text("DEMO / SIMULATION", exact=True)).to_be_visible(timeout=20000)
        section.get_by_role("button", name="Run frozen plan", exact=True).click()
        expect(section).to_contain_text("1 / 1 accepted", timeout=30000)
        expect(section).to_contain_text("1 / 1 complete pairs")
        expect(section).to_contain_text("Independent acceptance: passed")
        section.get_by_text('Delivery and independent checks', exact=True).click()
        with page.expect_download() as download:
            section.get_by_role('button', name='Download portable report', exact=True).click()
        assert download.value.suggested_filename == 'reflect-evaluation.html'
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        portable = page.request.get(
            dashboard + f"/api/evaluations/{identity}/report?format=json",
            headers={"X-Reflect-API-Version": str(API_VERSION)},
        )
        assert portable.ok and portable.json()["pairs"]["both_accepted"] == 1
        artifacts = Path(os.environ.get("REFLECT_E2E_ARTIFACTS", tmp_path))
        artifacts.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(artifacts / f"evaluation-{width}.png"), full_page=True)
        browser.close()
    detail = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "from reflect.core import main; main()",
            "evaluate",
            "inspect",
            identity,
            "--db-path",
            str(db),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
        cwd=tmp_path,
    )
    assert json.loads(detail.stdout)["report"]["pairs"]["both_accepted"] == 1
