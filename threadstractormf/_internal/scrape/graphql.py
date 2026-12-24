"""Walk a Threads GraphQL profile cursor with an injected request operation."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from threadstractormf._internal.discovery.request_template import RequestTemplate, build_body
from threadstractormf._internal.scrape.report import ScrapeReport
from threadstractormf._parsing import _parse_post_node
from threadstractormf.models import Post


class _NonJsonResponse(Exception):
    """The GraphQL endpoint answered with HTML instead of JSON."""


class _StaleTemplate(Exception):
    """The captured query no longer resolves and may be rediscovered once."""


def walk_graphql(
    template: RequestTemplate,
    username: str,
    user_id: str | None,
    *,
    limit: int | None,
    exclude_reposts: bool,
    report: ScrapeReport,
    collected: list[Post],
    request: Callable[..., Any],
    invalidate_template: Callable[[], None],
    page_size: int,
    max_pages: int,
) -> list[Post]:
    """Walk until the server ends, a limit is met or the bounded budget expires.

    Append each post to ``collected`` immediately. If a later page fails, the
    caller can return already-valid posts without trying to reconstruct them.
    """
    target_id = template.variables.get("userID") or template.user_id or user_id
    if not target_id:
        raise _NonJsonResponse("could not determine the target account id")

    variables: dict[str, Any] = {
        "after": None,
        "allow_page_info_for_lox_user": False,
        "before": None,
        "first": page_size,
        "last": None,
        "userID": target_id,
    }
    out: list[Post] = []
    seen_ids: set[str] = set()
    cursor: str | None = None
    seen_cursors: set[str] = set()
    page_budget = max_pages
    if limit is not None:
        page_budget = min(max_pages, max(1, -(-limit // page_size) + 2))
    for _ in range(page_budget):
        variables["after"] = cursor
        body = build_body(template, variables)
        resp = request("POST", template.endpoint, data=body)
        report.pages_fetched += 1
        try:
            payload = resp.json()
        except ValueError as exc:
            ctype = resp.headers.get("content-type") or "no content-type"
            report.api_error = (
                f"GraphQL returned {resp.status_code} {ctype.split(';')[0]} "
                f"instead of JSON ({exc.__class__.__name__}); stale doc_id or __rev"
            )
            raise _NonJsonResponse(report.api_error) from exc
        if not (payload.get("data") and payload["data"].get("mediaData")):
            errors = payload.get("errors") or []
            if errors:
                messages = "; ".join(
                    str(error.get("message", error))[:60]
                    for error in errors[:2]
                    if isinstance(error, dict)
                ) or "no detail"
                report.api_error = f"GraphQL returned errors: {messages}"
                report.stop_reason = "the API rejected the query"
                invalidate_template()
                raise _StaleTemplate(report.api_error)
            report.stop_reason = "mediaData absent"
            break

        media_data = payload["data"]["mediaData"]
        for edge in media_data.get("edges", []) or []:
            node = edge.get("node") or {}
            post = _parse_post_node(node, fallback_username=username)
            if not post:
                report.unparsed += 1
                continue
            if exclude_reposts and post.username.lower() != username.lower():
                report.reposts_skipped += 1
                continue
            if post.id in seen_ids:
                continue
            seen_ids.add(post.id)
            out.append(post)
            collected.append(post)
            if limit is not None and len(out) >= limit:
                break
        if limit is not None and len(out) >= limit:
            report.stop_reason = f"limit reached ({limit})"
            break

        page_info = media_data.get("page_info") or {}
        if not isinstance(page_info, dict) or not page_info.get("has_next_page"):
            report.stop_reason = "the server reports no further pages"
            break
        next_cursor = page_info.get("end_cursor")
        if not next_cursor or not isinstance(next_cursor, str):
            report.stop_reason = "page_info carries no usable end_cursor"
            break
        if next_cursor in seen_cursors:
            report.stop_reason = "the server repeated the cursor"
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    else:
        report.truncated = True
        report.stop_reason = f"page budget of {page_budget} exhausted"
    return out[:limit] if limit is not None else out
