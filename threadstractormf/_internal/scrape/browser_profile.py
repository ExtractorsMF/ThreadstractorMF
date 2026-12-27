"""Optional Playwright avatar enrichment for a Threads profile."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from threadstractormf._backend import (
    chromium_executable_path,
    chromium_launch_args,
    to_playwright_cookies,
)
from threadstractormf._internal.scrape.profile import valid_username

_PROFILE_PIC_JS = """() => document.querySelector('img[src*="t51.2885-19"]')?.src
    || document.querySelector('img[src*="s150x150"][src*="profile"]')?.src
    || null"""


def fetch_profile_pic(
    username: str,
    cookies: Any,
    *,
    require_playwright: Callable[[], None],
) -> str | None:
    """Try to read the avatar without making optional browser failures fatal."""
    if not valid_username(username):
        return None
    try:
        require_playwright()
        from playwright.sync_api import sync_playwright

        # Preserve the cookie domain dot so Chromium can send session cookies.
        pw = to_playwright_cookies(cookies)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                args=chromium_launch_args(),
                executable_path=chromium_executable_path(),
            )
            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
            )
            if pw:
                context.add_cookies(cast("Any", pw))
            page = context.new_page()
            page.goto(f"https://www.threads.com/@{username}", wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            pic = page.evaluate(_PROFILE_PIC_JS)
            browser.close()
            return str(pic) if pic else None
    except Exception:
        return None
