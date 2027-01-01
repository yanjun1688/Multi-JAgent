"""Real-browser smoke test for the Tix Enterprise Monochrome NEXUS workspace UI."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Real-browser smoke test for Multi-JAgent")
    parser.add_argument(
        "--dashboard-url",
        default=os.getenv("MULTIJ_FRONTEND_URL", "http://127.0.0.1:4173"),
        help="前端控制台地址（默认 MULTIJ_FRONTEND_URL 或 http://127.0.0.1:4173；8787 只提供 API）",
    )
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--shots-dir", default="")
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    dashboard = args.dashboard_url.rstrip("/")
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

        page = open_page(1440, 900, "workspace")
        page.goto(dashboard + "/?theme=light", wait_until="networkidle")
        page.wait_for_selector(".tix-header")
        check(page.locator(".tix-sider").count() == 1, "left sider renders")
        check(page.locator(".header-team .team-chip").count() == 5, "top header shows 5 AI team chips")

        # Open Zero-Friction New Chat Home
        page.locator("[data-action='new-chat-home']").click()
        page.wait_for_selector("#home-form")
        check(page.locator(".template-card").count() == 6, "new chat home renders 6 role scenario cards")
        if shots:
            page.screenshot(path=str(shots / "tix-home-light-1440.png"), full_page=False)

        # Return to active run & open Execute Trajectory inspector
        page.locator("[data-action='select-run']").first.click()
        page.wait_for_selector(".chat-thread")
        if page.locator(".tix-inspector").count() == 0:
            page.locator("[data-action='toggle-inspector']").click()
        page.wait_for_selector(".tix-inspector")
        check(page.locator(".tix-inspector").count() == 1, "right inspector opens on toggle")
        check(page.locator(".inspector-tab").count() == 4, "inspector has 4 segmented tabs")
        check(page.locator(".traj-summary").count() == 1, "trajectory summary strip renders")
        # Open Context X-Ray drawer if available on this run
        if page.locator("[data-action='open-xray']").count():
            page.locator("[data-action='open-xray']").click()
            page.wait_for_selector(".xray-banner")
            check(page.locator(".xray-banner").count() == 1 and page.locator(".xray-diff-grid").count() == 1, "context X-Ray drawer renders attribution & diff grid")
            page.locator("button[data-action='close-xray']").click()
            page.wait_for_selector(".xray-drawer", state="detached")
        page.locator(".mode-seg-btn[data-mode='split']").click()
        page.wait_for_timeout(150)
        check(page.locator(".mode-seg-btn[data-mode='split'].active").count() == 1, "chart switches to split mode")
        page.locator(".mode-seg-btn[data-mode='fused']").click()
        page.wait_for_timeout(150)
        overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        check(overflow <= 0, f"desktop 1440px has no horizontal overflow (overflow={overflow})")
        if shots:
            page.screenshot(path=str(shots / "tix-light-1440.png"), full_page=False)

        # Toggle to Dark Mode via header button
        page.locator(".tix-header [data-action='toggle-theme']").click()
        page.wait_for_timeout(300)
        theme_after = page.evaluate("() => document.documentElement.dataset.theme")
        check(theme_after == "dark", f"theme toggle switches to dark (got {theme_after})")
        if shots:
            page.screenshot(path=str(shots / "tix-dark-1440.png"), full_page=False)

        # Switch back to Light Mode
        page.wait_for_timeout(280)
        page.locator(".tix-header [data-action='toggle-theme']").click()
        page.wait_for_timeout(250)
        check(page.evaluate("() => document.documentElement.dataset.theme") == "light", "theme toggle switches back to light")

        # Test inspector tabs: tools -> members -> files
        page.locator(".inspector-tab[data-tab='tools']").click()
        page.wait_for_selector(".inspector-body")
        check(True, "inspector tools tab renders")

        page.locator(".inspector-tab[data-tab='members']").click()
        page.wait_for_selector(".subagent-card")
        min_card_h = page.evaluate("() => Math.min(...Array.from(document.querySelectorAll('.subagent-card')).map(el => el.getBoundingClientRect().height))")
        check(min_card_h >= 80, f"subagent cards are not vertically squashed (minHeight={min_card_h:.1f}px)")

        # Collapsed sidebar has no overlapping brand/toggle icons
        page.locator("[data-action='toggle-sider']").click()
        page.wait_for_timeout(200)
        brand_hidden = page.evaluate("() => getComputedStyle(document.querySelector('.tix-sider .brand-btn')).display === 'none'")
        check(brand_hidden, "collapsed sidebar hides brand button cleanly")
        page.locator("[data-action='toggle-sider']").click()
        page.wait_for_timeout(200)

        # Search modal shows OS-appropriate shortcut (Ctrl+K on Windows)
        page.locator(".tix-header [data-action='open-search']").click()
        page.wait_for_selector("#search-title")
        search_title = page.locator("#search-title").inner_text()
        check("⌘K" not in search_title, f"search modal avoids macOS ⌘K on Windows ({search_title})")
        page.locator("button[data-action='close-search']").click()
        page.wait_for_selector("#search-title", state="detached")

        page.locator(".inspector-tab[data-tab='files']").click()
        page.wait_for_selector(".code-viewer")
        check(True, "inspector files tab renders file list & code viewer")

        # Test DeepSeek-style permission popover inside composer
        page.locator(".perm-trigger").click()
        page.wait_for_selector(".perm-menu")
        check(page.locator(".perm-option").count() == 3, "permission menu shows 3 options")
        page.locator(".perm-option[data-mode='read_only']").click()
        page.wait_for_timeout(350)
        check("仅可查看" in page.locator(".perm-trigger").inner_text(), "permission switches to read_only")
        page.locator(".perm-trigger").click()
        page.wait_for_selector(".perm-menu")
        page.locator(".perm-option[data-mode='workspace_write']").click()
        page.wait_for_timeout(350)
        check("工作区内修改" in page.locator(".perm-trigger").inner_text(), "permission switches back to workspace_write")

        # Test New Task modal
        page.locator(".tix-header [data-action='open-directive']").click()
        page.wait_for_selector("#directive-form")
        page.locator("button[data-action='close-directive']").first.click()
        page.wait_for_selector("#directive-form", state="detached")
        check(True, "directive modal opens and closes cleanly")

        # Test mobile 390px
        mobile = open_page(390, 844, "workspace-mobile")
        mobile.goto(dashboard + "/?theme=light", wait_until="networkidle")
        mobile.wait_for_selector(".tix-header")
        m_overflow = mobile.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        check(m_overflow <= 0, f"mobile 390px has no horizontal overflow (overflow={m_overflow})")
        if shots:
            mobile.screenshot(path=str(shots / "tix-mobile.png"), full_page=False)

        browser.close()

    print(f"\nBrowser smoke summary: {checks} checks, {len(problems)} problems")
    for p in problems:
        print(f" - {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
