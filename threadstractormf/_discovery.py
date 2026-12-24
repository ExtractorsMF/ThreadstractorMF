"""Discover the current GraphQL request parameters from the live web app.

Why this module exists
----------------------
The Threads profile-media query is a *persisted query*: the client sends no
query text, only ``fb_api_req_friendly_name`` plus the ``doc_id`` that indexes
the server-side copy. When Meta edits the query it registers a **new** doc_id
and the old one stops resolving — the server answers

    {"errors": [{"message": "execution error", "severity": "CRITICAL"}]}

which says nothing about what went wrong. That is exactly what a hardcoded
constant cannot survive: v1.2.0 shipped ``doc_id 37598244946487292`` and it
went stale, so every scrape silently fell through to the slow DOM fallback.

The id is a server-side index. It cannot be derived, guessed, or computed — the
only source of truth is the request the web app itself issues. So we watch that
request once, keep it, and replay it.

Measured, not assumed
---------------------
Comparing the page-1 request against page-3 of the same scroll (2026-10):

* identical across pages: ``doc_id``, ``fb_dtsg``, ``lsd``, ``jazoest``,
  ``__rev``, ``__s``, ``__hsi``, ``av``, ``__crn``, ``__spin_*``, ``__user``
* different per request: ``__csr``, ``__dyn``, ``__hsdp``, ``__sjsp``,
  ``__req`` (a counter) and ``variables``

Replaying with only the stable set — the per-request nonces dropped, cursor
moved to page 2 — returned 10 edges and 0 errors. So a captured template is
reusable for every page of the walk.

The nonces are still stored. They are anti-abuse tokens rather than part of the
query, and keeping them costs nothing; if a future deploy starts demanding them
per request, re-using the captured values is the first thing to try.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from threadstractormf._internal.discovery import cache as _template_cache
from threadstractormf._internal.discovery.capture import _extract_user_id as _extract_user_id
from threadstractormf._internal.discovery.capture import _GuardedRoutes as _CaptureGuardedRoutes
from threadstractormf._internal.discovery.capture import _parse_variables as _parse_variables
from threadstractormf._internal.discovery.capture import capture_template
from threadstractormf._internal.discovery.request_template import _GRAPHQL_PATH as _GRAPHQL_PATH
from threadstractormf._internal.discovery.request_template import RequestTemplate
from threadstractormf._internal.discovery.request_template import (
    build_body as build_body,  # noqa: F401
)

# The query we need a template for. Stable across doc_id rotations: Meta reuses
# the friendly name and issues a new id.
MEDIA_QUERY_NAME = "BarcelonaProfileMediaTabRefetchableDirectQuery"

# Where the capture lives. XDG, with the documented fallbacks, so the template
# survives across CLI invocations — the whole point is to pay for the browser
# once, not once per process.
_CACHE_SUBDIR = "threadstractormf"
_CACHE_FILENAME = "request_template.json"

# How long an unused template is kept. The tokens in it are session-bound and
# therefore dead long before this, so it is a grace period for convenience,
# not for correctness: recapturing costs one browser launch.
_CACHE_MAX_AGE_DAYS = 14

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Only these are replayed. Verified stable across pages; see the module
# docstring. Anything else the browser sends is a per-request nonce.
STABLE_FIELDS = (
    "doc_id",
    "fb_api_req_friendly_name",
    "fb_api_caller_class",
    "fb_dtsg",
    "lsd",
    "jazoest",
    "av",
    "__user",
    "__a",
    "__rev",
    "__s",
    "__hsi",
    "__hs",
    "__crn",
    "__spin_r",
    "__spin_b",
    "__spin_t",
    "dpr",
    "__ccg",
    "server_timestamps",
)

# Kept but not replayed by default: re-used as a base if the stable set ever
# stops being enough.
NONCE_FIELDS = ("__csr", "__dyn", "__hsdp", "__sjsp", "__hblp", "__comet_req")


def session_fingerprint(cookies: Any) -> str:
    """A stable key for *which account* a captured template belongs to.

    Why this exists: the captured request carries session-bound tokens — ``lsd``,
    ``fb_dtsg``, ``__s``, ``__hsi``, and ``av`` (the caller's own id). Replaying
    them under a different account's cookies gets the query refused, and each
    refusal rediscovered and overwrote the file, so two users sharing a machine
    traded the cache back and forth and every scrape paid the browser.

    Keyed by a hash of the session cookie rather than the raw value: the cache
    file is user-readable, and a sessionid is a live credential.
    """
    values: list[str] = []
    for cookie in cookies or ():
        name = getattr(cookie, "name", None)
        if name in {"sessionid", "ds_user_id"}:
            values.append(f"{name}={getattr(cookie, 'value', '')}")
    if not values:
        # Anonymous: the tokens are not tied to an account, so one shared
        # bucket is correct and still avoids a recapture per profile.
        return "anonymous"
    digest = hashlib.sha256("\n".join(sorted(values)).encode()).hexdigest()[:16]
    return digest


def _cache_path(fingerprint: str = "anonymous", username: str = "") -> Path:
    """XDG cache location for the captured template.

    One file per (session, account). Both parts matter: the tokens are bound to
    the session, and the captured ``variables.userID`` — the account the browser
    actually queried — belongs to the profile that was visited. A template
    captured for @a is meaningless for @b.
    """
    return _template_cache.cache_path(
        fingerprint, username, subdir=_CACHE_SUBDIR, filename=_CACHE_FILENAME
    )


def legacy_cache_path() -> Path:
    """The pre-1.3 single-file cache, kept so it can be cleaned up or ignored."""
    return _template_cache.cache_root() / _CACHE_SUBDIR / _CACHE_FILENAME


def load_template(fingerprint: str = "anonymous", username: str = "") -> RequestTemplate | None:
    """Read the cached template for this session, or None when absent/corrupt.

    A cache that cannot be parsed is treated as absent rather than fatal: the
    caller's response to a missing template is to capture a new one, and that
    path must not itself raise.
    """
    return _template_cache.load_template(_cache_path(fingerprint, username))


def save_template(
    template: RequestTemplate, fingerprint: str = "anonymous", username: str = ""
) -> None:
    """Persist the template so the next run skips the browser.

    Best effort: a read-only or full home must not break a scrape that is
    otherwise working in memory.

    Written to a temporary file and renamed, so a crash or a second process
    reading mid-write cannot leave truncated JSON behind. Parallel scrapes on
    one machine are normal for scrapmf, and a corrupt cache would send every
    one of them back to the browser.

    Old templates are pruned: one file per (session, account), so every
    logout/login and every new profile adds a file, and nothing was ever
    removing them. The tokens in them are dead by then, so they are pure
    clutter. Only files untouched for ``_CACHE_MAX_AGE_DAYS`` go, and the one
    just written is excluded from the sweep.
    """
    path = _cache_path(fingerprint, username or template.username)
    _template_cache.save_template(template, path, max_age_days=_CACHE_MAX_AGE_DAYS)


def _prune_old_templates(keep: Path) -> None:
    """Delete cached templates nobody has looked at in a while.

    Best effort and deliberately conservative: an error here must never matter
    to a scrape that already has its template, and a file is only removed once
    it is clearly stale. Anything that is not a plain file is left alone.
    """
    _template_cache.prune_old_templates(keep, max_age_days=_CACHE_MAX_AGE_DAYS)


def clear_template(fingerprint: str = "anonymous", username: str = "") -> None:
    """Drop the cached template after the server rejected it."""
    _template_cache.clear_template(_cache_path(fingerprint, username))


class _GuardedRoutes(_CaptureGuardedRoutes):
    """Compatibility entry point for guarded route callbacks."""

    def __init__(self, captured: list[dict[str, str]]) -> None:
        super().__init__(captured, MEDIA_QUERY_NAME)


def discover(username: str, cookies: Any, *, guarded: bool = False) -> RequestTemplate:
    """Capture a replayable template by watching the web app's own request.

    Raises RuntimeError when no matching request was observed — the caller
    decides whether that is fatal or just a reason to fall back.
    """
    return capture_template(
        username, cookies, guarded=guarded, query_name=MEDIA_QUERY_NAME,
        stable_fields=STABLE_FIELDS, nonce_fields=NONCE_FIELDS,
        user_agent=_UA, routes_factory=_GuardedRoutes,
        parse_variables=_parse_variables, extract_user_id=_extract_user_id,
    )


def discover_and_cache(username: str, cookies: Any) -> RequestTemplate:
    """Capture a template and persist it for subsequent runs."""
    template = discover(username, cookies)
    save_template(template, session_fingerprint(cookies), template.username)
    return template
