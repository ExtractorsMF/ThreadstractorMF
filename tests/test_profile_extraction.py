"""The profile facade keeps its cache and patchable browser/parser boundaries."""

from __future__ import annotations

import sys
import types

import httpx
import pytest

import threadstractormf.api as api_module
from threadstractormf._internal.scrape.profile import profile_og_image
from threadstractormf.api import ThreadsAPI

AVATAR = "https://scontent.cdninstagram.com/v/t51.2885-19/avatar.jpg?x=1&y=2"


def _profile_html(
    username="user", image="https://scontent.cdninstagram.com/v/t51.2885-19/avatar.jpg?x=1&amp;y=2",
    canonical=None,
):
    canonical = canonical or f"https://www.threads.com/@{username}"
    return (
        '<html><head><meta content="' + image + '" property="og:image">'
        '<link href="' + canonical.replace("@", "&#064;") + '" rel="canonical">'
        '</head><body><script>{"userID":"42"}</script></body></html>'
    )


def test_profile_uses_og_image_without_browser_when_json_pic_is_missing():
    api = ThreadsAPI(httpx.Cookies())
    api._profile_html = lambda _username: _profile_html()
    api._fetch_profile_pic_via_playwright = lambda _username: (_ for _ in ()).throw(
        AssertionError("HTML metadata should avoid launching the browser")
    )

    profile = api.get_profile("user")

    assert profile.user_id == "42"
    assert profile.profile_pic_url == AVATAR
    assert profile.profile_pic_media is not None
    assert profile.profile_pic_media.url == AVATAR


@pytest.mark.parametrize("canonical", [
    "https://www.threads.com/@other",
    "https://www.threads.com/@user/post/123",
    "https://untrusted.example/@user",
    "http://www.threads.com/@user",
    "https://[broken",
])
def test_og_image_rejects_another_page(canonical):
    assert profile_og_image(_profile_html(canonical=canonical), "user") is None


@pytest.mark.parametrize("image", [
    "https://other.example/avatar.jpg",
    "http://scontent.cdninstagram.com/avatar.jpg",
    "https://other.example@evil.example/avatar.jpg",
    "https://guest@www.cdninstagram.com/avatar.jpg",
    "https://scontent.cdninstagram.com/avatar.jpg#fragment",
    "https://[broken",
])
def test_og_image_rejects_untrusted_urls(image):
    assert profile_og_image(_profile_html(image=image), "user") is None


def test_malformed_og_metadata_does_not_break_profile_lookup():
    api = ThreadsAPI(httpx.Cookies())
    api._profile_html = lambda _username: _profile_html(image="https://[broken")
    api._fetch_profile_pic_via_playwright = lambda _username: None

    profile = api.get_profile("user")

    assert profile.user_id == "42"
    assert profile.profile_pic_url is None


def test_og_image_needs_a_canonical_profile_and_json_pic_keeps_precedence():
    assert profile_og_image('<meta property="og:image" content="' + AVATAR + '">', "user") is None
    api = ThreadsAPI(httpx.Cookies())
    api._profile_html = lambda _username: (
        _profile_html() + '{"profile_pic_url":"https://scontent.cdninstagram.com/json.jpg"}'
    )
    assert api.get_profile("user").profile_pic_url == "https://scontent.cdninstagram.com/json.jpg"


def test_profile_html_rejects_unsafe_names_before_request():
    api = ThreadsAPI(httpx.Cookies())
    api._request_with_rate_limit = lambda *_a, **_kw: (_ for _ in ()).throw(
        AssertionError("invalid username must not make a request")
    )
    assert api._profile_html("../other") is None
    assert api._profile_cache == {}


def test_profile_uses_facade_parser_and_avatar_hooks(monkeypatch):
    api = ThreadsAPI(httpx.Cookies())
    api._profile_html = lambda username: "<html>stub</html>"
    parsed = []
    monkeypatch.setattr(
        api_module, "_parse_profile_html",
        lambda html: (parsed.append(html) or ("42", "lsd", None)),
    )
    monkeypatch.setattr(api_module, "_guess_ext", lambda _url: "webp")
    api._fetch_profile_pic_via_playwright = lambda username: (
        "https://scontent.cdninstagram.com/v/t51.1/avatar.jpg"
    )
    profile = api.get_profile("@user/media")

    assert parsed == ["<html>stub</html>"]
    assert profile.username == "user"
    assert profile.user_id == api._user_id_cache["user"] == "42"
    assert api._lsd == "lsd"
    assert profile.profile_pic_media is not None
    assert profile.profile_pic_media.id == "user_profile"
    assert profile.profile_pic_media.ext == "webp"


def test_avatar_browser_keeps_domain_cookie_and_uses_facade_requirement(monkeypatch):
    cookie = types.SimpleNamespace(
        name="sessionid", value="test", domain=".threads.com",
        path="/", secure=True,
    )
    api = ThreadsAPI([cookie])
    seen = {}
    monkeypatch.setattr(
        api_module, "_require_playwright",
        lambda: seen.setdefault("required", True),
    )

    class Page:
        def goto(self, url, *, wait_until):
            seen["url"] = url
            assert wait_until == "domcontentloaded"

        def wait_for_timeout(self, milliseconds):
            seen["wait"] = milliseconds

        def evaluate(self, js):
            assert "querySelector" in js
            return "https://scontent.cdninstagram.com/v/t51.1/avatar.jpg"

    class Context:
        def add_cookies(self, cookies):
            seen["cookies"] = cookies

        def new_page(self):
            return Page()

    class Browser:
        def new_context(self, *, user_agent):
            assert "Mozilla" in user_agent
            return Context()

        def close(self):
            seen["closed"] = True

    class Playwright:
        chromium = types.SimpleNamespace(
            launch=lambda **_kwargs: Browser(),
        )

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    sync_api = types.ModuleType("playwright.sync_api")
    sync_api.sync_playwright = Playwright
    playwright = types.ModuleType("playwright")
    playwright.sync_api = sync_api
    monkeypatch.setitem(sys.modules, "playwright", playwright)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api)

    assert api._fetch_profile_pic_via_playwright("user").endswith("/avatar.jpg")
    assert seen["required"] is True
    assert seen["url"] == "https://www.threads.com/@user"
    assert seen["wait"] == 3000
    assert seen["cookies"][0]["domain"] == ".threads.com"
    assert seen["closed"] is True


def test_safe_mode_never_calls_avatar_browser():
    api = ThreadsAPI(httpx.Cookies(), stop_on_restriction=True)
    api._profile_html = lambda _username: None
    api._fetch_profile_pic_via_playwright = lambda _username: (_ for _ in ()).throw(
        AssertionError("safe mode must not launch the avatar browser")
    )
    assert api.get_profile("user").profile_pic_url is None
