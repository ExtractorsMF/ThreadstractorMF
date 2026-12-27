"""Browser fallback for public Threads profiles when GraphQL is unavailable."""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any, cast

from threadstractormf._backend import (
    chromium_executable_path,
    chromium_launch_args,
    to_playwright_cookies,
)
from threadstractormf._internal.scrape.browser_dom_query import RENDERED_POSTS_JS
from threadstractormf._internal.scrape.browser_posts import (
    append_rendered_posts,
    merge_captured_videos,
)
from threadstractormf._internal.scrape.report import DomScrape
from threadstractormf.models import Post


def scrape_browser_posts(
    cookies: Any,
    username: str,
    limit: int | None,
    *,
    authenticated: bool,
    require_playwright: Callable[[], None],
    scroll_wait_ms: int,
    jitter_scrolls: int,
    ceiling_reason: str,
    stop_rendering_reason: str,
    limit_reason: str,
) -> DomScrape:
    """Scroll patiently; a page that stops rendering is not proven complete."""
    require_playwright()
    from playwright.sync_api import sync_playwright

    # Public profile views can be more complete without session cookies.
    pw = to_playwright_cookies(cookies) if authenticated else []
    posts: list[Post] = []
    captured: list[Any] = []

    def on_response(resp: Any) -> None:
        try:
            if "json" not in resp.headers.get("content-type", ""):
                return
            url = resp.url.lower()
            if "graphql" not in url and "/api/" not in url:
                return
            captured.append(resp.json())
        except Exception:
            pass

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
            try:
                context.add_cookies(cast("Any", pw))
            except Exception:
                pass
        page = context.new_page()
        page.on("response", on_response)
        page.goto(f"https://www.threads.com/@{username}/media", wait_until="domcontentloaded")
        page.wait_for_timeout(random.uniform(2800, 3600))
        seen_permalinks: set[str] = set()
        empty_rounds = 0
        prev_time_count = 0
        reason = ""
        for scroll in range(60):
            page.mouse.wheel(0, 4000)
            # Shorter waits once caused a lazy-loading profile to look exhausted.
            wait_ms = (
                random.uniform(scroll_wait_ms, scroll_wait_ms * 1.6)
                if scroll < jitter_scrolls else scroll_wait_ms
            )
            page.wait_for_timeout(wait_ms)
            time_count = page.evaluate("() => document.querySelectorAll('time[datetime]').length")
            if time_count == prev_time_count:
                empty_rounds += 1
                if empty_rounds >= 5:
                    reason = stop_rendering_reason
                    break
                continue
            empty_rounds = 0
            prev_time_count = time_count
            data = page.evaluate(RENDERED_POSTS_JS)
            append_rendered_posts(data, username, seen_permalinks, posts, limit)
            if limit is not None and len(posts) >= limit:
                reason = limit_reason
                break
        else:
            reason = ceiling_reason
        browser.close()

    # Videos from XHR are appended only after rendering has finished.
    merge_captured_videos(posts, captured)
    if limit is not None:
        posts = posts[:limit]
    return DomScrape(posts=posts, exhausted=reason == limit_reason, reason=reason)
