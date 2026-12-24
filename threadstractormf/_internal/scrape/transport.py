"""Threads API headers, backend construction and bounded request retries."""

from __future__ import annotations

import time
from typing import Any

import httpx

from threadstractormf._backend import CurlClient, is_retryable_status, is_transient_error
from threadstractormf.auth import get_csrf_token
from threadstractormf.rate_limit import (
    ApiRateLimiter,
    RateLimitConfig,
    backoff_sleep,
    parse_retry_after,
)


def graphql_headers(cookies: Any, lsd: str) -> dict[str, str]:
    """LSD from a template must agree with the form body."""
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "X-CSRFToken": get_csrf_token(cookies) or "",
        "X-IG-App-ID": "238260118697367",
        "X-ASBD-ID": "129477",
        "Referer": "https://www.threads.com/",
        "X-FB-LSD": lsd,
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors",
    }


def build_client(
    *,
    impersonate: str | None,
    cookies: Any,
    headers: dict[str, str],
    timeout: float,
) -> Any:
    """Preserve httpx as the default and curl_cffi as an optional backend."""
    if impersonate:
        return CurlClient(
            impersonate=impersonate,
            cookies=cookies,
            headers=headers,
            connect_timeout=5.0,
            total_timeout=max(30.0, timeout * 2),
        )
    site_timeout = httpx.Timeout(connect=5.0, read=timeout, write=10.0, pool=5.0)
    return httpx.Client(
        cookies=cookies, headers=headers, timeout=site_timeout,
        follow_redirects=True, http2=True,
    )


def request_with_rate_limit(
    client: Any,
    method: str,
    url: str,
    *,
    limiter: ApiRateLimiter,
    config: RateLimitConfig,
    stop_on_restriction: bool,
    **kwargs: Any,
) -> Any:
    """Retry only transient failures; safe mode disables retries and redirects."""
    if stop_on_restriction:
        flag = "allow_redirects" if isinstance(client, CurlClient) else "follow_redirects"
        kwargs[flag] = False
    if config.enabled:
        limiter.wait()

    max_retries = 0 if stop_on_restriction else config.max_retries
    last_exc: BaseException | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = client.request(method, url, **kwargs)
        except Exception as exc:
            if attempt < max_retries and is_transient_error(exc):
                last_exc = exc
                backoff_sleep(attempt, base=config.backoff_base)
                continue
            raise
        if stop_on_restriction:
            from threadstractormf.safety import check_response

            check_response(resp)
        if is_retryable_status(resp.status_code):
            if resp.status_code == 429:
                limiter.penalize()
            if attempt < max_retries:
                retry_after = parse_retry_after(dict(resp.headers))
                if retry_after is not None:
                    time.sleep(retry_after)
                else:
                    backoff_sleep(attempt, base=config.backoff_base)
                continue
            last_exc = None
            resp.raise_for_status()
            return resp  # pragma: no cover
        resp.raise_for_status()
        limiter.relax()
        return resp
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("request failed without an exception")
