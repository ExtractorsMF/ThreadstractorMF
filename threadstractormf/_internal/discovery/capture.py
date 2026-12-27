"""Capture a replayable GraphQL request from the Threads browser session."""

from __future__ import annotations

import json
import time
from collections import deque
from collections.abc import Callable
from typing import Any, cast
from urllib.parse import parse_qs

from threadstractormf._backend import (
    chromium_executable_path,
    chromium_launch_args,
    to_playwright_cookies,
)
from threadstractormf._internal.discovery.request_template import _GRAPHQL_PATH, RequestTemplate


class _GuardedRoutes:
    """Serialize guarded discovery traffic; callbacks may re-enter during fetch."""

    def __init__(self, captured: list[dict[str, str]], query_name: str) -> None:
        self.pending: deque[Any] = deque()
        self.captured = captured
        self.query_name = query_name
        self.error: BaseException | None = None
        self.busy = False

    def __call__(self, route: Any) -> None:
        from types import SimpleNamespace

        from threadstractormf.safety import SiteRestriction, check_response

        self.pending.append(route)
        if self.busy:
            return
        self.busy = True
        try:
            while self.pending:
                current = self.pending.popleft()
                if self.error or self.captured:
                    current.abort()
                    continue
                try:
                    request = current.request
                    if request.resource_type not in ("document", "script", "xhr", "fetch"):
                        current.abort()
                        continue
                    data = request.post_data or ""
                    endpoint = request.url.split("?")[0].rstrip("/")
                    if endpoint == _GRAPHQL_PATH and self.query_name in data:
                        self.captured.append({k: v[0] for k, v in parse_qs(data).items()})
                        current.abort()
                        continue
                    response = current.fetch(max_redirects=0, timeout=15000)
                    try:
                        view = SimpleNamespace(
                            status_code=response.status, headers=response.headers
                        )
                        check_response(view)
                        if request.resource_type != "script":
                            view.text = response.text()
                            check_response(view)
                        current.fulfill(response=response)
                    finally:
                        response.dispose()
                except (SiteRestriction, Exception) as exc:
                    self.error = exc
                    current.abort()
        finally:
            self.busy = False


def capture_template(
    username: str,
    cookies: Any,
    *,
    guarded: bool,
    query_name: str,
    stable_fields: tuple[str, ...],
    nonce_fields: tuple[str, ...],
    user_agent: str,
    routes_factory: Callable[[list[dict[str, str]]], _GuardedRoutes],
    parse_variables: Callable[[str | None], dict[str, Any]],
    extract_user_id: Callable[[dict[str, str]], str],
) -> RequestTemplate:
    """Watch the web app; guarded mode routes requests through safety checks."""
    from playwright.sync_api import sync_playwright

    captured: list[dict[str, str]] = []
    url = f"https://www.threads.com/@{username}/media"

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            args=chromium_launch_args(),
            executable_path=chromium_executable_path(),
        )
        try:
            context = browser.new_context(
                user_agent=user_agent, service_workers="block" if guarded else "allow"
            )
            pw = to_playwright_cookies(cookies)
            if pw:
                try:
                    context.add_cookies(cast("Any", pw))
                except Exception:
                    if guarded:
                        raise
            page = context.new_page()

            def on_request(request: Any) -> None:
                try:
                    post_data = request.post_data or ""
                except Exception:
                    return
                if query_name not in post_data or "graphql" not in request.url.lower():
                    return
                captured.append({k: v[0] for k, v in parse_qs(post_data).items()})

            if guarded:
                routes = routes_factory(captured)
                context.route("**/*", routes)
                try:
                    page.goto(url, wait_until="commit", timeout=45000)
                    deadline = time.monotonic() + 30
                    while not captured and not routes.error and time.monotonic() < deadline:
                        page.wait_for_timeout(100)
                finally:
                    if routes.error:
                        raise routes.error
            else:
                page.on("request", on_request)
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(8000)
                try:
                    page.mouse.wheel(0, 4000)
                    page.wait_for_timeout(3000)
                except Exception:
                    pass
        finally:
            browser.close()

    for body in captured:
        if body.get("doc_id") and body.get("lsd"):
            template = RequestTemplate(
                params={k: body[k] for k in stable_fields if k in body},
                nonces={k: body[k] for k in nonce_fields if k in body},
                variables=parse_variables(body.get("variables")),
                username=username.lstrip("@"),
                user_id=extract_user_id(body),
                endpoint=_GRAPHQL_PATH,
                captured_at=time.time(),
            )
            if template.is_usable():
                return template
    raise RuntimeError(
        f"no {query_name} request observed while loading {url}; "
        "Threads may have changed its client, or the profile is unavailable"
    )


def _parse_variables(raw: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _extract_user_id(body: dict[str, str]) -> str:
    try:
        parsed = json.loads(body.get("variables") or "{}")
    except ValueError:
        return ""
    uid = parsed.get("userID")
    return str(uid) if uid else ""
