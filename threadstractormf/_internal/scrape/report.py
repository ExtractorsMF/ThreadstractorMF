"""Scrape result and diagnostic counters shared by the facade and CLI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ScrapeReport:
    """Counters and stop conditions for a single get_posts() call."""

    posts: int = 0
    media: int = 0
    unparsed: int = 0
    reposts_skipped: int = 0
    no_media: int = 0
    pages_fetched: int = 0
    truncated: bool = False
    stop_reason: str = ""
    used_fallback: bool = False
    fallback_reason: str = ""
    api_error: str = ""
    limit: int | None = None
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0
    filtered: int = 0
    profile_pic: bool = False


@dataclass
class DomScrape:
    """Posts read in the browser and the reason its scroll walk stopped."""

    posts: list[Any] = field(default_factory=list)
    exhausted: bool = False
    reason: str = ""


def coerce_dom(value: Any) -> DomScrape:
    """Accept DomScrape or legacy plain lists returned by browser test stubs."""
    if isinstance(value, DomScrape):
        return value
    return DomScrape(posts=list(value) if value else [])


def _finish_report(report: ScrapeReport, posts: list[Any]) -> None:
    """Compute post/media counters after the final source has been selected."""
    report.posts = len(posts)
    report.media = sum(len(getattr(p, "media", ())) for p in posts)
    report.no_media = sum(1 for p in posts if not getattr(p, "media", ()))
