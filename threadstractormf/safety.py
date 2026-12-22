"""Fail-closed mode for orchestrators that cannot tolerate account restrictions."""
from email.utils import parsedate_to_datetime
from math import ceil
from time import time
from urllib.parse import urlsplit


def _retry_after(response: object) -> str:
    headers = getattr(response, "headers", {})
    raw = str(headers.get("retry-after") or headers.get("Retry-After") or "").strip()
    if not raw or len(raw) > 64:
        return ""
    try:
        if raw.isascii() and raw.isdigit():
            seconds = min(int(raw), 2**63 - 1)
        else:
            seconds = max(0, ceil(parsedate_to_datetime(raw).timestamp() - time()))
    except (ValueError, TypeError, OverflowError, OSError):
        return ""
    return f"; Retry-After: {seconds}"


class SiteRestriction(BaseException):
    """Do not let broad ``except Exception`` fallback handlers swallow a block."""


def check_response(response: object, *, media: bool = False) -> None:
    """Stop before any retry or alternate extractor can issue another request."""
    status = getattr(response, "status_code", None)
    if status in (301, 302, 303, 307, 308):
        location = getattr(response, "headers", {}).get("location", "")
        path = urlsplit(str(location)).path.lower().strip("/").split("/")
        if any(segment in {"login", "challenge", "checkpoint", "captcha"} for segment in path):
            raise SiteRestriction(f"challenge_required: site redirect{_retry_after(response)}")
    if status in (401, 403, 429) or (status == 503 and _retry_after(response)):
        raise SiteRestriction(f"HTTP Error {status}: site restriction{_retry_after(response)}")
    content_type = str(getattr(response, "headers", {}).get("content-type", "")).lower()
    if "text/html" in content_type or "application/json" in content_type:
        if media and status == 200:
            # A CDN must return media, never a login page or JSON challenge.
            raise SiteRestriction("challenge_required: unexpected non-media response")
        if media:
            return
        body = str(getattr(response, "text", ""))[:200_000].lower()
        if any(marker in body for marker in (
            "challenge_required", "checkpoint_required", "login_required",
            "verify your account", "confirm your identity",
        )):
            raise SiteRestriction("challenge_required: site restriction")
