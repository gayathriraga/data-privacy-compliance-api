import os

import pytest
from playwright.sync_api import expect, sync_playwright

from tests.integration.test_stack import BASE, ROOT, config

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(os.getenv("RUN_STACK_TESTS") != "1", reason="Compose stack required"),
]


def login(page, username):
    page.goto(BASE)
    page.get_by_role("link", name="Sign in to your workspace").click()
    page.locator("#username").fill(username)
    page.locator("#password").fill(config()["DEMO_PASSWORD"])
    page.locator("#kc-login").click()
    expect(page.get_by_role("heading", name="Policy, put to the test.")).to_be_visible(
        timeout=30000
    )


def test_login_upload_findings_export_and_logout():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context()
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        login(page, "analyst")
        page.locator("#rules").select_option(label="general / 2.0.0")
        page.locator("#csv").set_input_files(ROOT / "examples/general.csv")
        page.get_by_role("button", name="Run evaluation").click()
        expect(
            page.locator("#downloads").get_by_role("link", name="Download findings")
        ).to_be_visible(timeout=90000)
        page.locator("#outcome").select_option("fail")
        expect(page.locator("#findings tr").first).to_be_visible()
        with page.expect_download() as download:
            page.get_by_role("link", name="Download findings").click()
        assert download.value.suggested_filename.endswith("findings.csv")
        page.screenshot(path="test-results/dashboard.png", full_page=True)
        page.get_by_role("button", name="Sign out").click()
        try:
            expect(page.get_by_role("link", name="Sign in to your workspace")).to_be_visible(
                timeout=30000
            )
        except AssertionError:
            page.screenshot(path="test-results/logout-failure.png", full_page=True)
            raise
        assert not errors, errors
        context.close()
        context = browser.new_context(viewport={"width": 390, "height": 844})
        page = context.new_page()
        login(page, "reviewer")
        expect(page.locator("#upload-form")).to_have_count(0)
        page.screenshot(path="test-results/reviewer-mobile.png", full_page=True)
        browser.close()
