"""GraphQL pagination is independent of the HTTP backend and browser."""

from __future__ import annotations

import json

import pytest

from threadstractormf._internal.discovery.request_template import RequestTemplate
from threadstractormf._internal.scrape.graphql import _StaleTemplate, walk_graphql
from threadstractormf._internal.scrape.report import ScrapeReport

IMAGE = "https://scontent.cdninstagram.com/v/t51.1/a.jpg"


def _page(code: str, *, next_cursor: str | None = None) -> dict:
    return {
        "data": {"mediaData": {
            "edges": [{"node": {"thread_items": [{"post": {
                "pk": code, "code": code, "user": {"username": "user"},
                "taken_at": 1700000000,
                "image_versions2": {"candidates": [{"width": 1080, "url": IMAGE}]},
            }}]}}],
            "page_info": {
                "has_next_page": next_cursor is not None, "end_cursor": next_cursor,
            },
        }},
    }


class _Response:
    status_code = 200
    headers = {"content-type": "application/json"}

    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


def _template() -> RequestTemplate:
    return RequestTemplate(
        params={"doc_id": "captured", "lsd": "session-lsd"},
        variables={"userID": "42", "__relay_internal__pv__BarcelonaFlag": True},
    )


def _walk(request, report, collected, invalidate=lambda: None):
    return walk_graphql(
        _template(), "user", "viewer-id", limit=None, exclude_reposts=True,
        report=report, collected=collected, request=request,
        invalidate_template=invalidate, page_size=12, max_pages=200,
    )


def test_page_failure_keeps_every_post_collected_before_the_exception():
    seen = []
    report = ScrapeReport()
    collected = []

    def request(method, endpoint, *, data):
        seen.append(json.loads(data["variables"]))
        if len(seen) == 1:
            return _Response(_page("P1", next_cursor="cursor-1"))
        raise OSError("next page unavailable")

    with pytest.raises(OSError, match="next page unavailable"):
        _walk(request, report, collected)

    assert [post.id for post in collected] == ["P1"]
    assert report.pages_fetched == 1
    assert [page["after"] for page in seen] == [None, "cursor-1"]
    assert all(page["userID"] == "42" for page in seen)
    assert all(page["__relay_internal__pv__BarcelonaFlag"] for page in seen)


def test_rejected_template_is_invalidated_once_and_never_mistaken_for_empty():
    invalidations = []
    report = ScrapeReport()
    with pytest.raises(_StaleTemplate):
        _walk(
            lambda *args, **kwargs: _Response({
                "errors": [{"message": "execution error"}], "data": {},
            }),
            report, [], lambda: invalidations.append(True),
        )

    assert invalidations == [True]
    assert report.pages_fetched == 1
    assert report.stop_reason == "the API rejected the query"
    assert "execution error" in report.api_error
