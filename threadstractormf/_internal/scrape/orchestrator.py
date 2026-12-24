"""Choose GraphQL, bounded template recapture or the browser fallback."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from threadstractormf._internal.scrape.graphql import _StaleTemplate
from threadstractormf._internal.scrape.report import DomScrape, ScrapeReport
from threadstractormf.models import Post


class ScrapeSource(Protocol):
    """The narrow facade hooks used by the scrape coordinator."""

    stop_on_restriction: bool
    last_report: ScrapeReport

    def _resolve_user_id(self, username: str) -> str: ...

    def _walk_graphql(
        self,
        username: str,
        user_id: str | None,
        *,
        limit: int | None,
        exclude_reposts: bool,
        report: ScrapeReport,
        collected: list[Post],
    ) -> list[Post]: ...

    def _fetch_posts_via_playwright(self, username: str, limit: int | None) -> Any: ...


def _walk_with_recapture(
    source: ScrapeSource,
    username: str,
    user_id: str | None,
    *,
    limit: int | None,
    exclude_reposts: bool,
    report: ScrapeReport,
    collected: list[Post],
    warn: Callable[[str], None],
) -> list[Post]:
    try:
        return source._walk_graphql(
            username, user_id, limit=limit, exclude_reposts=exclude_reposts,
            report=report, collected=collected,
        )
    except _StaleTemplate as exc:
        if source.stop_on_restriction:
            raise RuntimeError(
                "safe mode: GraphQL template rejected; no browser recapture"
            ) from exc
        warn(
            "the cached GraphQL query id is no longer accepted; "
            "capturing the current one and retrying"
        )
        # The new query revision begins at page one; never merge stale results.
        collected.clear()
        try:
            out = source._walk_graphql(
                username, user_id, limit=limit, exclude_reposts=exclude_reposts,
                report=report, collected=collected,
            )
            report.api_error = ""
            return out
        except Exception as retry_exc:
            warn(
                "the GraphQL query is still rejected after recapture "
                f"({retry_exc.__class__.__name__}); falling back"
            )
            if not report.api_error:
                report.api_error = (
                    "GraphQL query rejected and no replacement doc_id could be captured"
                )
            return []


def scrape_posts(
    source: ScrapeSource,
    username: str,
    *,
    limit: int | None,
    exclude_reposts: bool,
    warn: Callable[[str], None],
    finish_report: Callable[[ScrapeReport, list[Any]], None],
    coerce_dom: Callable[[Any], DomScrape],
) -> list[Post]:
    """Preserve partial API results and never open DOM in safe mode."""
    username = username.lstrip("@").split("/")[0]
    collected: list[Post] = []
    report = ScrapeReport(limit=limit)
    source.last_report = report
    try:
        user_id = None
        try:
            user_id = source._resolve_user_id(username)
        except Exception as exc:
            # Discovery can still learn the account id from captured variables.
            report.api_error = f"userID: {exc.__class__.__name__}"

        out = _walk_with_recapture(
            source, username, user_id, limit=limit,
            exclude_reposts=exclude_reposts, report=report,
            collected=collected, warn=warn,
        )
        if out:
            finish_report(report, out)
            return out
    except Exception as exc:
        if source.stop_on_restriction:
            raise
        if collected:
            report.truncated = True
            warn(f"GraphQL pagination stopped early ({exc.__class__.__name__})")
            partial = collected[:limit] if limit is not None else collected
            finish_report(report, partial)
            return partial
        detail = report.api_error or f"{exc.__class__.__name__}: {exc}"
        warn(
            f"GraphQL API path unavailable ({detail}); "
            "falling back to the Playwright scraper, which is slower."
        )

    if source.stop_on_restriction:
        finish_report(report, collected)
        return collected

    report.used_fallback = True
    # A page that stops rendering is not proof that the profile is complete.
    report.truncated = True
    dom = coerce_dom(source._fetch_posts_via_playwright(username, limit))
    posts = dom.posts
    report.fallback_reason = dom.reason
    if dom.reason:
        report.stop_reason = dom.reason
    if not posts:
        warn(
            f"no posts found for @{username}. The account may be empty or "
            "private, or the session may lack access."
        )
    finish_report(report, posts)
    return posts
