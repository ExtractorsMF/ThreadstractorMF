"""Safe mode must not issue another request after an account restriction."""
import httpx
import pytest

from threadstractormf.api import ThreadsAPI
from threadstractormf.downloader import download_media
from threadstractormf.models import Media
from threadstractormf.safety import SiteRestriction, check_response


@pytest.mark.parametrize("code", [401, 403, 429, 503])
def test_retry_after(code, monkeypatch):
    monkeypatch.setattr("threadstractormf.safety.time", lambda: 784111700)
    for value in ("77", "Sun, 06 Nov 1994 08:49:37 GMT"):
        response = httpx.Response(code, headers={"Retry-After": value})
        with pytest.raises(SiteRestriction, match="Retry-After: 77$"):
            check_response(response, media=True)


@pytest.mark.parametrize("code", [401, 403, 429])
def test_api_stops_after_one_restricted_request(code):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(code, headers={"Retry-After": "60"})

    api = ThreadsAPI({}, stop_on_restriction=True)
    api._client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SiteRestriction, match=f"HTTP Error {code}"):
        api._request_with_rate_limit("GET", "https://www.threads.com/@user")
    assert len(seen) == 1


def test_api_rejects_challenge_before_redirect():
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(302, headers={"Location": "/challenge/check"})

    api = ThreadsAPI({}, stop_on_restriction=True)
    api._client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    with pytest.raises(SiteRestriction, match="challenge_required"):
        api._request_with_rate_limit("GET", "https://www.threads.com/@user")
    assert seen == ["/@user"]


def test_safe_mode_disables_other_http_retries():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(503)

    api = ThreadsAPI({}, stop_on_restriction=True)
    api._client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(httpx.HTTPStatusError):
        api._request_with_rate_limit("GET", "https://www.threads.com/@user")
    assert len(seen) == 1


def test_download_stops_on_403_without_retry(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(403)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    media = Media(id="123", post_id="123", index=1, type="image",
                  url="https://scontent.cdninstagram.com/media.jpg", ext="jpg")
    with pytest.raises(SiteRestriction, match="HTTP Error 403"):
        download_media(media, tmp_path, client=client, rate_limit=False,
                       stop_on_restriction=True)
    assert len(seen) == 1


def test_challenge_response_stops_without_browser_fallback():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200, text="<html>checkpoint_required</html>",
            headers={"content-type": "text/html"},
        )

    api = ThreadsAPI({}, stop_on_restriction=True)
    api._client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SiteRestriction, match="challenge_required"):
        api.get_posts("user")
    assert len(seen) == 1


def test_empty_api_result_does_not_launch_browser(monkeypatch):
    api = ThreadsAPI({}, stop_on_restriction=True)
    monkeypatch.setattr(api, "_resolve_user_id", lambda _user: "123")
    monkeypatch.setattr(api, "_walk_graphql", lambda *_a, **_kw: [])

    def no_browser(*_a, **_kw):
        raise AssertionError("safe mode must not start the DOM scraper")

    monkeypatch.setattr(api, "_fetch_posts_via_playwright", no_browser)
    assert api.get_posts("user") == []


def test_discovery_aborts_queued_requests_on_restriction():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from threadstractormf._discovery import _GuardedRoutes

    routes = _GuardedRoutes([])
    first, queued = Mock(), Mock()
    first.request = SimpleNamespace(resource_type="document", post_data=None, url="https://x/")

    def fetch(**kwargs):
        assert kwargs["max_redirects"] == 0
        routes(queued)
        return Mock(status=429, headers={})

    first.fetch.side_effect = fetch
    routes(first)
    assert isinstance(routes.error, SiteRestriction)
    first.abort.assert_called_once()
    queued.abort.assert_called_once()
    queued.fetch.assert_not_called()


def test_guarded_discovery_captures_without_sending_the_query():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from threadstractormf._discovery import MEDIA_QUERY_NAME, _GuardedRoutes

    captured = []
    route = Mock()
    route.request = SimpleNamespace(
        resource_type="xhr", url="https://www.threads.com/graphql/query/",
        post_data=f"fb_api_req_friendly_name={MEDIA_QUERY_NAME}&doc_id=123",
    )
    _GuardedRoutes(captured)(route)
    assert captured[0]["doc_id"] == "123"
    route.fetch.assert_not_called()
    route.abort.assert_called_once()
