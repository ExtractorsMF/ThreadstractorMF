"""Meta CDN allowlist shared by browser parsing and media download."""

from __future__ import annotations

import re
from urllib.parse import urlparse

_CDN_HOST_SUFFIXES = (
    ".cdninstagram.com",
    ".cdninstagram.net",
    ".fbcdn.net",
)


def is_valid_media_url(url: str) -> bool:
    """Accept HTTPS media from approved CDN suffixes, never substrings."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
        ):
            return False
        host = (parsed.hostname or "").lower().rstrip(".")
        if not any(host == suffix[1:] or host.endswith(suffix) for suffix in _CDN_HOST_SUFFIXES):
            return False
        path = parsed.path.lower()
        has_ext = bool(re.search(r"\.(jpg|jpeg|png|webp|gif|mp4|webm|mov|avi)(\?|$)", path))
        has_media_path = (
            "/v/t51." in path or "/image/" in path or "/video/" in path or "/media/" in path
        )
        return has_ext or has_media_path or bool(parsed.query)
    except Exception:
        return False
