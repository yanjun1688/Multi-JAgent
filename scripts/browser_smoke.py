"""Optional real-browser smoke test for the dashboard and DeskFlow example.

Requires the optional extra:   pip install -e ".[browser]"
Uses an installed Chrome/Chromium channel (default: chrome).

Example:
    python scripts/browser_smoke.py --app-url http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Real-browser smoke test for Multi-JAgent")
    parser.add_argument("--dashboard-url", default="http://127.0.0.1:8787")
    parser.add_argument("--app-url", default="", help="Optional URL of a running DeskFlow reference app")
    parser.add_argument("--channel", default="chrome", help="Playwright browser channel (chrome, msedge or empty)")
    parser.add_argument("--shots-dir", default="", help="Optional directory for verification screenshots")
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    dashboard = args.dashboard_url.rstrip("/")
    app_url = args.app_url.rstrip("/")
    shots = Path(args.shots_dir).expanduser().resolve() if args.shots_dir else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    checks = 0

    def check(condition: bool, label: str) -> None:
        nonlocal checks
        checks += 1
        if not condition:
            problems.append(label)
            print(f"[FAIL] {label}")
        else:
            print(f"[PASS] {label}")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel or None, headless=True)

        def open_page(width: int, height: int, label: str):
            page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
            page.set_default_timeout(int(args.timeout * 1000))
            page.on(
                "console",
                lambda message: problems.append(f"{label} console {message.type}: {message.text}")
                if message.type == "error"
                else None,
            )
            page.on("pageerror", lambda error: problems.append(f"{label} pageerror: {error}"))
            return page

        page = open_page(1440, 1000, "dashboard")
        page.goto(dashboard + "/#/overview", wait_until="networkidle")
        page.wait_for_selector(".hero")
        check(page.locator(".metric-card").count() == 4, "dashboard overview shows four metric cards")
        if shots:
            page.screenshot(path=str(shots / "dashboard-overview.png"), full_page=True)
        page.locator("[data-nav='runs']").click()
        page.wait_for_selector(".runs-table, .empty-state")
        check(True, "dashboard run ledger renders")
        if page.locator(".run-row").count():
            page.locator(".run-row").first.click()
            page.wait_for_selector(".stage-detail")
            check(page.locator(".stepper-panel .stage-node").count() == 7, "run detail shows seven stage nodes")
            if shots:
                page.screenshot(path=str(shots / "dashboard-run.png"), full_page=True)
            if page.locator(".artifact-card").count():
                page.locator(".artifact-card").first.click()
                page.wait_for_selector(".artifact-content .markdown-body, .artifact-content .code-view, .artifact-content .html-preview")
                check(page.locator(".artifact-drawer").count() == 1, "evidence artifact preview opens")
                page.locator(".artifact-drawer [data-action='close-artifact']").first.click()
                page.wait_for_selector(".artifact-drawer", state="detached")
        page.locator("[data-nav='agents']").click()
        page.wait_for_selector(".agent-grid")
        check(page.locator(".agent-card").count() == 7, "crew manifest shows seven roles")
        page.locator("[data-nav='system']").click()
        page.wait_for_selector(".provider-panel")
        check(page.locator(".provider-panel").count() == 1, "system page shows provider configuration")
        if shots:
            page.screenshot(path=str(shots / "dashboard-system.png"), full_page=True)
        page.locator("[data-nav='overview']").click()
        page.wait_for_selector(".hero")
        page.locator("[data-action='new-run']").first.click()
        page.wait_for_selector(".create-modal")
        check(page.locator("#create-run-form").count() == 1, "new delivery modal opens")
        page.keyboard.press("Escape")
        page.wait_for_selector(".create-modal", state="detached")

        mobile = open_page(390, 844, "dashboard-mobile")
        mobile.goto(dashboard + "/#/overview", wait_until="networkidle")
        mobile.wait_for_selector(".hero")
        overflow = mobile.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check(overflow <= 1, f"dashboard has no page-level horizontal overflow at 390px (got {overflow}px)")

        if app_url:
            app = open_page(1440, 1000, "deskflow")
            app.goto(app_url + "/", wait_until="networkidle")
            app.wait_for_selector(".stat-value")
            check(app.locator(".stat-card").count() == 4, "DeskFlow overview shows four stat cards")
            if shots:
                app.screenshot(path=str(shots / "deskflow-overview.png"), full_page=True)
            app.locator("[data-nav='tickets']").click()
            app.wait_for_selector(".ticket-table, .empty-state")
            check(True, "DeskFlow ticket list renders")
            if app.locator(".ticket-title-button").count():
                app.locator(".ticket-title-button").first.click()
                app.wait_for_selector(".drawer #drawer-title")
                check(app.locator(".drawer [role='dialog'], .drawer").count() == 1, "ticket detail drawer opens")
                app.keyboard.press("Escape")
                app.wait_for_selector(".drawer", state="detached")
            mobile_app = open_page(375, 812, "deskflow-mobile")
            mobile_app.goto(app_url + "/#/overview", wait_until="networkidle")
            mobile_app.wait_for_selector(".stat-value")
            app_overflow = mobile_app.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            check(app_overflow <= 1, f"DeskFlow has no page-level horizontal overflow at 375px (got {app_overflow}px)")

        browser.close()

    print(f"\n{checks} checks, {len(problems)} problem(s)")
    for problem in problems:
        print("PROBLEM:", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
