"""Threads profile HTML caching, account resolution and avatar media metadata."""

from __future__ import annotations

import re
from collections.abc import Callable
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

from threadstractormf._internal.download.media_url import is_valid_media_url
from threadstractormf._parsing import _guess_ext
from threadstractormf.models import Media, Profile, sanitize_filename

ProfileParser = Callable[[str], tuple[str | None, str | None, str | None]]


class _ProfileHeadMetadata(HTMLParser):
    """Read only the canonical URL and social preview image from HTML tags."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.canonical: str | None = None
        self.image: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "link" and "canonical" in (values.get("rel") or "").lower().split():
            self.canonical = self.canonical or values.get("href")
        elif tag == "meta" and (values.get("property") or "").lower() == "og:image":
            self.image = self.image or values.get("content")


def profile_og_image(html: str, username: str) -> str | None:
    """Use a profile's own preview image, never a post's or another user's."""
    if not valid_username(username):
        return None
    head_end = re.search(r"</head\s*>", html, flags=re.IGNORECASE)
    metadata = _ProfileHeadMetadata()
    metadata.feed(html[:head_end.end()] if head_end else html)

    try:
        canonical = urlsplit(unescape(metadata.canonical or ""))
        image = unescape(metadata.image or "").strip()
        image_url = urlsplit(image)
        # Accessing .port also validates malformed port values.
        if canonical.port not in (None, 443):
            return None
    except ValueError:
        return None
    if (
        canonical.scheme != "https"
        or canonical.hostname not in {
            "www.threads.com", "threads.com", "www.threads.net", "threads.net",
        }
        or canonical.username is not None
        or canonical.password is not None
        or canonical.path.rstrip("/").lower() != f"/@{username.lower()}"
        or canonical.query
        or canonical.fragment
    ):
        return None
    if image_url.username is not None or image_url.password is not None or image_url.fragment:
        return None
    return image if is_valid_media_url(image) else None


def valid_username(username: str) -> bool:
    return bool(username and re.fullmatch(r"[A-Za-z0-9._]+", username))


def profile_html(
    username: str,
    cache: dict[str, str],
    request: Callable[..., Any],
) -> str | None:
    """Fetch a valid profile once; network failures are best-effort misses."""
    if not valid_username(username):
        return None
    cached = cache.get(username)
    if cached is not None:
        return cached
    try:
        response = request("GET", f"https://www.threads.com/@{username}")
    except Exception:
        return None
    html = str(response.text)
    cache[username] = html
    return html


def resolve_user_id(
    username: str,
    cache: dict[str, str],
    fetch_html: Callable[[str], str | None],
    parse_html: ProfileParser,
) -> tuple[str, str | None]:
    """Return the profile account ID, never a post ID from unrelated HTML."""
    if username in cache:
        return cache[username], None
    html = fetch_html(username)
    if html is not None:
        user_id, lsd, _pic = parse_html(html)
        if user_id:
            cache[username] = user_id
            return user_id, lsd
    raise ValueError(f"could not resolve userID for @{username}")


def parse_profile(
    html: str | None,
    username: str,
    cache: dict[str, str],
    parse_html: ProfileParser,
) -> tuple[str | None, str | None, str | None]:
    """Seed the ID cache when HTML identifies the account."""
    if html is None:
        return None, None, None
    user_id, lsd, pic = parse_html(html)
    if user_id:
        cache[username] = user_id
    if not pic:
        pic = profile_og_image(html, username)
    return user_id, lsd, pic


def build_profile(
    username: str, user_id: str | None, pic: str | None,
    *, guess_ext: Callable[[str], str] = _guess_ext,
) -> Profile:
    """Keep avatar naming and extension consistent with media downloads."""
    media = None
    if pic:
        stem = f"{sanitize_filename(username)}_profile"
        media = Media(
            id=stem, post_id=stem, index=1, type="image",
            url=pic, ext=guess_ext(pic),
        )
    return Profile(
        username=username, user_id=user_id,
        profile_pic_url=pic, profile_pic_media=media,
    )
