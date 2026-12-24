"""Threads GraphQL client — implemented via Brave sniffing of threads.com.

Sniff: POST https://www.threads.com/graphql/query
  form-encoded; the query is a *persisted* one, so the client sends no query
  text, only fb_api_req_friendly_name + the doc_id that indexes the server-side
  copy. Meta rotates that id whenever the query changes, so it is captured from
  the live web app and cached rather than hardcoded — see _discovery.py.
  variables: {"after":null,"first":11,"userID":"<userID>", ...}
  headers: X-CSRFToken, X-IG-App-ID 238260118697367, X-ASBD-ID 129477,
  Referer threads.com, lsd, jazoest
  Respuesta: data.mediaData.edges[].node.thread_items[0].post
  { id, pk, code, user, caption, taken_at, image_versions2, carousel_media, video_versions }

post_id mapping: post.code if present else raw pk. Media.id = post_id / post_id_1 for carousels.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import httpx

from threadstractormf._discovery import (
    RequestTemplate,
    clear_template,
    discover_and_cache,
    load_template,
    session_fingerprint,
)
from threadstractormf._internal.scrape.browser_profile import fetch_profile_pic
from threadstractormf._internal.scrape.browser_scrape import scrape_browser_posts
from threadstractormf._internal.scrape.graphql import _NonJsonResponse, walk_graphql
from threadstractormf._internal.scrape.graphql import _StaleTemplate as _StaleTemplate
from threadstractormf._internal.scrape.orchestrator import scrape_posts
from threadstractormf._internal.scrape.profile import (
    build_profile,
    parse_profile,
    profile_html,
    resolve_user_id,
)
from threadstractormf._internal.scrape.report import (
    DomScrape,
    ScrapeReport,
    _finish_report,
    coerce_dom,
)
from threadstractormf._internal.scrape.transport import (
    build_client,
    graphql_headers,
    request_with_rate_limit,
)

# Re-exported for backwards compat (tests import these from here).
from threadstractormf._parsing import _guess_ext as _guess_ext
from threadstractormf._parsing import _parse_post_node as _parse_post_node  # noqa: F401
from threadstractormf._parsing import _parse_profile_html
from threadstractormf._parsing import _pick_best_image as _pick_best_image  # noqa: F401
from threadstractormf._parsing import _pick_best_video as _pick_best_video  # noqa: F401
from threadstractormf.auth import load_netscape_cookies
from threadstractormf.models import Media as Media
from threadstractormf.models import Post, Profile
from threadstractormf.rate_limit import ApiRateLimiter, RateLimitConfig

# The GraphQL endpoint. The request's parameters — doc_id above all — are not
# hardcoded here: see threadstractormf._discovery, which captures them from the
# live web app. A hardcoded doc_id is exactly what rotted in 1.2.0.
_GRAPHQL_URL = "https://www.threads.com/graphql/query"

# Posts requested per GraphQL round trip. Kept at the value Threads was
# observed to serve; pagination (see get_posts) walks the cursor instead of
# asking for a bigger page, so a format change is less likely to break us.
_PAGE_SIZE = 12
# Hard stop for the cursor walk when no --limit is given. Sized to cover real
# profiles in full (200 pages x 12 = 2400 posts) rather than to be fast; the
# adaptive limiter in rate_limit.ApiRateLimiter handles the pacing, so a long
# walk is slow instead of risky. When a limit is set the budget is derived from
# it instead (see get_posts).
_MAX_PAGES = 200

# How many times one scrape may capture a GraphQL request template: once to get
# a starting point, once after the server rejected the one we had. Beyond that
# the problem is not a rotated id, and retrying only hammers the endpoint.
_MAX_TEMPLATE_ATTEMPTS = 2

# How the browser fallback's scroll walk ended. The ceiling is the only exit
# that means truncation outright; the others leave it genuinely unclear, and the
# summary should not claim otherwise.
_CEILING_REASON = "the scroll ceiling was reached"
_STOP_RENDERING_REASON = "the profile stopped rendering new posts"
_LIMIT_REASON = "the requested limit was reached"


def _warn(message: str) -> None:
    """Diagnostic on stderr.

    stdout carries the "one line per downloaded file" contract that scrapmf
    parses, so anything informational must go to stderr instead.
    """
    print(f"threadstractormf: {message}", file=sys.stderr, flush=True)


# Pacing for the DOM fallback's scroll walk. See the loop in
# _fetch_posts_via_playwright for why the wait is not jittered throughout:
# too short a wait makes the walk mistake "not rendered yet" for "end of
# profile". v1.0.1 read whole profiles with 3000ms; 91a3a45 broke that.
_SCROLL_WAIT_MS = 3000
_SCROLL_JITTER_SCROLLS = 3

# Inject the session cookies into the DOM fallback?
#
# Measured, not assumed: on a 9-post profile the fallback returns 4 posts with
# the session cookies attached and all 9 without them. Threads serves a logged-in
# client a truncated profile view whose own tab query answers
# has_next_page=false after 4 posts; the anonymous view carries the whole
# timeline. v1.0.5 scraped the profile without them (it stripped the leading
# dot off every cookie domain, which made them host-only and unsent) and read
# the account in full; v1.1.0 "fixed" the dot, the session arrived, and the
# scrape silently lost 5 of 9 posts.
#
# So the dot is correct for the download/GraphQL paths — it is what makes
# threads.net session cookies reach www.threads.net — but wrong for reading a
# public profile page. Keeping both behaviours behind one flag is why this is a
# parameter and not a revert.
_PROFILE_FALLBACK_AUTHENTICATED = False


def _require_playwright() -> None:
    """Raise an actionable ImportError when the browser extra is missing.

    Without this, a fallback to the DOM scraper surfaces as a bare
    ``ImportError: No module named 'playwright'``, which says nothing about how
    to fix it. ``playwright`` lives in the optional ``browser`` extra, and the
    browser binaries are a separate download, so both steps are spelled out.
    """
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            "playwright is required for this step but is not installed.\n"
            "  pip install 'threadstractormf[browser]'\n"
            "  playwright install chromium\n"
            "It is only needed when the GraphQL API path is unavailable; if you "
            "only need the fast path, check that your cookies are valid."
        ) from exc



class ThreadsAPI:
    """Low-level client. Used by Threadscraper."""

    def __init__(
        self,
        cookies: httpx.Cookies | Any | str | Path,
        *,
        impersonate: str | None = None,
        timeout: float = 15.0,
        rate_limit_config: RateLimitConfig | None = None,
        stop_on_restriction: bool = False,
    ):

        if isinstance(cookies, (str, Path)):
            cookies = load_netscape_cookies(cookies)
        self.cookies = cookies
        self.impersonate = impersonate
        self.timeout = timeout
        self._client: Any = None
        # True only for a client this class built. An injected one (tests, a
        # caller supplying their own session) is never discarded or rebuilt.
        self._owns_client = False
        self.rate_limit_config = rate_limit_config or RateLimitConfig()
        self.stop_on_restriction = stop_on_restriction
        self._api_limiter = ApiRateLimiter(
            rps=self.rate_limit_config.rps, enabled=self.rate_limit_config.enabled
        )
        self._user_id_cache: dict[str, str] = {}
        # Profile HTML is fetched by both user-id resolution and get_profile; a
        # scrape that does both should not pay for two requests.
        self._profile_cache: dict[str, str] = {}
        self._lsd: str | None = None
        # Replayable GraphQL request parameters, discovered from the web app.
        # Keyed by username: the captured variables carry the userID of the
        # account the browser queried, which is only valid for that profile.
        self._templates: dict[str, RequestTemplate] = {}
        self._template: RequestTemplate | None = None
        self._template_attempted: set[str] = set()
        self._template_attempts = 0
        self._fingerprint_cache: str | None = None
        self._has_session_cache: bool | None = None
        # Counters for the most recent get_posts() call, so the CLI can report a
        # truncated scrape instead of ending in silence.
        self.last_report = ScrapeReport()

    def _headers(self) -> dict[str, str]:
        # The captured template carries the lsd the request was built with, and
        # it must agree with the body's lsd: Threads pairs the two. Prefer the
        # template's; fall back to the one parsed off the profile page.
        lsd = ""
        if self._template is not None:
            lsd = self._template.params.get("lsd", "")
        if not lsd:
            lsd = self._lsd or ""
        return graphql_headers(self.cookies, lsd)

    def _get_client(self) -> Any:
        """Return the shared HTTP client.

        ``curl_cffi`` (Chrome TLS/JA4 impersonation) when ``impersonate`` was
        requested, otherwise ``httpx`` — the default path stays untouched.
        """
        if self._client:
            return self._client
        self._owns_client = True
        self._client = build_client(
            impersonate=self.impersonate,
            cookies=self.cookies,
            headers=self._headers(),
            timeout=self.timeout,
        )
        return self._client

    def _request_with_rate_limit(self, method: str, url: str, **kwargs) -> Any:
        """Rate-limited request with retries for *transient* failures only.

        Retries are driven by ``is_transient_error`` / ``is_retryable_status``,
        which cover both the httpx and the curl_cffi exception families. In
        particular a permanent 4xx (403 from Meta's WAF, 404, 400) now surfaces
        on the first attempt instead of burning the full exponential backoff
        (~60s) before reporting the very same error.

        Honours ``Retry-After`` when the server sends it, otherwise falls back to
        exponential backoff.
        """
        return request_with_rate_limit(
            self._get_client(), method, url, limiter=self._api_limiter,
            config=self.rate_limit_config,
            stop_on_restriction=self.stop_on_restriction, **kwargs,
        )

    def _profile_html(self, username: str) -> str | None:
        """Fetch and cache the profile page for ``username``.

        Shared by user-id resolution and the profile lookup so that a scrape
        which does both (the CLI does) pays for a single request instead of two.
        """
        return profile_html(username, self._profile_cache, self._request_with_rate_limit)

    def _has_session(self) -> bool:
        """Whether these cookies identify a logged-in account.

        Gates browser-based discovery, which can only capture what a
        logged-in page actually issues.
        """
        if self._has_session_cache is None:
            self._has_session_cache = session_fingerprint(self.cookies) != "anonymous"
        return self._has_session_cache

    def _fingerprint(self) -> str:
        """Cache key for the current session's captured template.

        Computed once: the cookies do not change over a client's life, and this
        runs on every page of the walk.
        """
        if self._fingerprint_cache is None:
            self._fingerprint_cache = session_fingerprint(self.cookies)
        return self._fingerprint_cache

    def _ensure_template(self, username: str) -> RequestTemplate | None:
        """Return a usable request template, discovering one if needed.

        Order: in-memory, then disk cache, then a browser capture.

        Two separate bounds, deliberately different in scope:

        * the per-profile guard stops the *same* target being re-attempted
          within one scrape, so "the browser is missing" fails once and fast
          instead of stalling on every page;
        * :attr:`_template_attempts` is global, because a batch scrape across
          many profiles must still not spend unbounded time in the browser.
        """
        key = username.lstrip("@").split("/")[0]
        if self.stop_on_restriction:
            from threadstractormf._discovery import discover, save_template

            fingerprint = self._fingerprint()
            cached_safe = self._templates.get(key) or load_template(fingerprint, key)
            if cached_safe is None:
                if not self._has_session() or key in self._template_attempted:
                    raise RuntimeError("safe discovery requires a valid Threads session")
                self._template_attempted.add(key)
                cached_safe = discover(key, self.cookies, guarded=True)
                save_template(cached_safe, fingerprint, key)
            self._templates[key] = cached_safe
            self._template = cached_safe
            return cached_safe
        cached_in_memory = self._templates.get(key)
        if cached_in_memory is not None:
            self._template = cached_in_memory
            return cached_in_memory

        # The cache is per (session, account): the captured tokens are bound to
        # the session that produced them, and the captured variables name the
        # profile the browser visited.
        fingerprint = self._fingerprint()
        cached = load_template(fingerprint, key)
        if cached is not None:
            self._templates[key] = cached
            self._template = cached
            return cached

        # Per profile, not per instance. A scraper reused across several
        # accounts must be able to discover for each one: a capture that
        # failed (or was skipped) for @a says nothing about @b. As a plain
        # flag this locked discovery out after the first target, so every
        # subsequent profile silently fell back to the DOM path.
        if key in self._template_attempted:
            return None
        self._template_attempted.add(key)

        # The two checks below abort without attempting anything, so they must
        # come *before* the budget is spent. Counting them turned a batch of
        # anonymous profiles into "the query was refused again after
        # recapturing its id" — which never happened, there was simply no
        # session to capture from and no browser to capture with.

        # Only a logged-in browser issues the media query. Verified: an
        # anonymous profile page fires only fetchBarcelonaExperimentQuery, so
        # launching a browser to capture the media query provably finds
        # nothing — about 15 wasted seconds on every anonymous scrape, for a
        # path that then falls back to the DOM scraper anyway. The captured
        # lsd and fb_dtsg are session-bound too, so a template captured for
        # one account cannot be replayed by another (measured: execution
        # error). Anonymous scraping keeps using the DOM path.
        if not self._has_session():
            _warn(
                "no GraphQL template cached and no session cookies, so the query "
                "cannot be discovered (Threads only issues it to a logged-in "
                "browser); using the DOM scraper, which is slower but works "
                "anonymously. Pass --cookies or --cookies-from-browser for the "
                "fast API path."
            )
            return None

        try:
            _require_playwright()
        except ImportError:
            # Degrade cleanly: no template, no browser, so the fast path is
            # impossible for this run. Say exactly how to enable it rather than
            # failing with a bare ImportError later.
            _warn(
                "no cached GraphQL template and the browser extra is missing, so "
                "the query parameters cannot be discovered. Install "
                "'threadstractormf[browser]' and 'playwright install chromium' to "
                "enable the fast API path."
            )
            return None

        # Everything above only checks whether an attempt is possible; from
        # here the browser really launches, so this is where the budget is
        # spent. Global on purpose: a batch scrape must not spend unbounded
        # time in the browser, however many profiles it visits.
        self._template_attempts += 1
        if self._template_attempts > _MAX_TEMPLATE_ATTEMPTS:
            # Two captures, two rejections: something structural changed.
            # Stop here rather than looping against Threads.
            _warn(
                "the GraphQL query was refused again after recapturing its id; "
                "stopping the fast path for this run"
            )
            return None

        try:
            template = discover_and_cache(username, self.cookies)
        except Exception as exc:
            _warn(
                f"could not capture the GraphQL request template "
                f"({exc.__class__.__name__}: {exc}); falling back to the DOM scraper"
            )
            return None

        self._templates[username.lstrip("@").split("/")[0]] = template
        self._template = template
        _warn(f"captured a current GraphQL doc_id ({template.doc_id})")
        return template

    def _invalidate_template(self) -> None:
        """Drop the template the server just rejected.

        Both the in-memory copy and the disk cache go, so the next attempt
        rediscovers rather than replaying a doc_id known to be dead.

        The per-profile guard is cleared as well: this is the server telling us
        the id is wrong, which is a *different* situation from having no way to
        get one, and it deserves its own capture. :attr:`_template_attempts` is
        what stops that from looping, and it stays global on purpose — a scrape
        must not spend unbounded time in the browser across many profiles.
        """
        username = self._template.username if self._template else ""
        self._templates.pop(username, None)
        self._template = None
        self._template_attempted.discard(username)
        clear_template(self._fingerprint(), username)

    def _resolve_user_id(self, username: str) -> str:
        user_id, lsd = resolve_user_id(
            username, self._user_id_cache, self._profile_html, _parse_profile_html,
        )
        if lsd:
            self._lsd = lsd
        return user_id

    def get_profile(self, username: str) -> Profile:
        username = username.lstrip("@").split("/")[0]
        try:
            html = self._profile_html(username)
            user_id, lsd, pic = parse_profile(
                html, username, self._user_id_cache, _parse_profile_html,
            )
            if lsd:
                self._lsd = lsd

            if not pic and not self.stop_on_restriction:
                # Best-effort: without a pic in the HTML, ask the browser.
                try:
                    pic = self._fetch_profile_pic_via_playwright(username)
                except Exception as exc:
                    _warn(
                        f"could not read the avatar for @{username} "
                        f"({exc.__class__.__name__}); continuing without it"
                    )

            return build_profile(username, user_id, pic, guess_ext=_guess_ext)
        except Exception as e:
            raise RuntimeError(f"get_profile failed for @{username}: {e}") from e

    def _fetch_profile_pic_via_playwright(self, username: str) -> str | None:
        return fetch_profile_pic(
            username, self.cookies, require_playwright=_require_playwright,
        )

    def _fetch_posts_via_playwright(
        self,
        username: str,
        limit: int | None,
        *,
        authenticated: bool = _PROFILE_FALLBACK_AUTHENTICATED,
    ) -> DomScrape:
        """Read browser posts, preserving the patchable API method and defaults."""
        return scrape_browser_posts(
            self.cookies, username, limit, authenticated=authenticated,
            require_playwright=_require_playwright,
            scroll_wait_ms=_SCROLL_WAIT_MS, jitter_scrolls=_SCROLL_JITTER_SCROLLS,
            ceiling_reason=_CEILING_REASON,
            stop_rendering_reason=_STOP_RENDERING_REASON,
            limit_reason=_LIMIT_REASON,
        )

    def _walk_graphql(
        self,
        username: str,
        user_id: str | None,
        *,
        limit: int | None,
        exclude_reposts: bool,
        report: ScrapeReport,
        collected: list[Post],
    ) -> list[Post]:
        """Walk GraphQL while preserving this patchable facade method."""
        template = self._ensure_template(username)
        if template is None:
            if not report.api_error:
                report.api_error = (
                    "no GraphQL request template available and discovery is "
                    "unavailable"
                )
            raise _NonJsonResponse(report.api_error)
        # The owned client captured headers before template discovery: rebuild
        # once to attach its LSD. Never replace an injected client/test mock.
        if self._client is not None and self._owns_client:
            self._client.close()
            self._client = None
        return walk_graphql(
            template, username, user_id, limit=limit,
            exclude_reposts=exclude_reposts, report=report, collected=collected,
            request=self._request_with_rate_limit,
            invalidate_template=self._invalidate_template,
            page_size=_PAGE_SIZE, max_pages=_MAX_PAGES,
        )

    def get_posts(
        self, username: str, *, limit: int | None = None, exclude_reposts: bool = True
    ) -> list[Post]:
        """Scrape the profile while keeping facade hooks and reporting intact."""
        return scrape_posts(
            self, username, limit=limit, exclude_reposts=exclude_reposts,
            warn=_warn, finish_report=_finish_report, coerce_dom=coerce_dom,
        )

    def close(self) -> None:
        if self._client:
            self._client.close()
            self._client = None
