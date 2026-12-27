"""Downloader — port of background.js:787-904 with post_id naming.

User rules:
  - media.id = post_id if post has a single media
  - media.id = f"{post_id}_{i}" for carousels (1-index)
  - filename = f"{media.id}.{ext}" (no datetime)
  - profile pic = f"{username}_profile.{ext}"
  - URL validated with isValidMediaUrl (CDN allowlist)
  - filename sanitized
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import httpx

from threadstractormf._backend import (
    CurlClient,
    StreamClient,
    is_transient_error,
)
from threadstractormf._internal.download.media_url import (
    _CDN_HOST_SUFFIXES as _CDN_HOST_SUFFIXES,  # noqa: F401
)
from threadstractormf._internal.download.media_url import is_valid_media_url as is_valid_media_url
from threadstractormf._internal.download.paths import CONTENT_DIRS as CONTENT_DIRS
from threadstractormf._internal.download.paths import _split_subfolder as _split_subfolder
from threadstractormf._internal.download.paths import media_filename
from threadstractormf._internal.download.transfer import transfer_media
from threadstractormf.archive import DownloadLedger, find_existing_for_post
from threadstractormf.models import Media, sanitize_filename
from threadstractormf.rate_limit import BatchCooldownLimiter

# Global limiter por defecto (port background.js:16-17). Se puede inyectar otro por llamada.
_default_limiter = BatchCooldownLimiter(
    cooldown_ms=2000, batch_size=100, batch_cooldown_ms=120000, jitter=0.2, enabled=True
)


# Browser-like headers: video endpoints (/v/t65.*) reject python-httpx UA with 403.
CDN_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.threads.net/",
}


# Retry policy for transient network errors (DNS resolution flaps, timeouts,
# CDN hiccups). Extra attempts give the resolver/network time to recover.
_DOWNLOAD_ATTEMPTS = 3
_DOWNLOAD_BACKOFF_S = (2.0, 5.0)

# Generous CDN timeouts: slow-yet-active transfers stay alive (read timeout is
# per-chunk, not total) and DNS/TLS setup gets breathing room on bad networks.
_CDN_TIMEOUT = httpx.Timeout(connect=15.0, read=45.0, write=45.0, pool=30.0)

# curl_cffi takes (connect, total): the second value bounds the whole transfer,
# so it must be well above the per-chunk httpx read budget or big videos on slow
# links get cut mid-download.
_CDN_CURL_TIMEOUT = (15.0, 900.0)


def _build_download_client(
    *, impersonate: str | None, headers: dict[str, str]
) -> StreamClient:
    """Create the CDN client: Chrome impersonation when asked, else httpx."""
    if impersonate:
        return CurlClient(
            impersonate=impersonate,
            headers=headers,
            connect_timeout=_CDN_CURL_TIMEOUT[0],
            total_timeout=_CDN_CURL_TIMEOUT[1],
        )
    return httpx.Client(follow_redirects=True, timeout=_CDN_TIMEOUT, http2=True)


class DownloadStatus(str, Enum):
    """Whether a media call actually fetched bytes.

    download_media used to return a bare Path from every branch, so a file the
    ledger already knew about was indistinguishable from a fresh download: the
    CLI announced both as "downloaded" and any summary built on it would have
    been fiction.
    """

    DOWNLOADED = "downloaded"
    SKIPPED = "skipped"  # the ledger already had this (post_id, index)
    ADOPTED = "adopted"  # found on disk under another name
    BLOCKED = "blocked"  # request blocked (403/429) and skip policy applied


@dataclass(frozen=True)
class DownloadOutcome:
    """Result of one media download: where it ended up, and how it got there."""

    path: Path
    status: DownloadStatus


def download_media(
    media: Media,
    dest: str | Path,
    *,
    client: StreamClient | None = None,
    impersonate: str | None = None,
    overwrite: bool = False,
    limiter: BatchCooldownLimiter | None = None,
    rate_limit: bool = True,
    filename_template: str | None = None,
    username: str | None = None,
    date_iso: str | None = None,
    ledger: DownloadLedger | None = None,
    adopt_existing: bool = True,
    stop_on_restriction: bool = False,
) -> DownloadOutcome:
    """Download a Media to dest.

    Returns where it landed plus whether bytes were actually fetched: a media
    the ledger already knew about returns SKIPPED, not DOWNLOADED.

    Applies anti rate-limit if ``rate_limit=True``. When ``filename_template`` is
    given it generates the filename (gallery-dl style).

    Skipping happens at three levels, cheapest first:

    1. ``(post_id, index)`` already in ``ledger`` — immune to the filename
       changing (a fixed extension guess, a different template, a date that
       rolled over);
    2. the exact destination file exists — records it in the ledger;
    3. with ``adopt_existing``, a file for the same ``post_id`` under a different
       name is adopted — this is what saves a historical archive from being
       re-downloaded when the naming scheme is corrected.

    Levels 2 and 3 make the ledger self-seeding: the first run after upgrading
    behaves exactly as before (filename dedup) while filling the ledger.
    ``overwrite`` bypasses all three.
    """
    if not is_valid_media_url(media.url):
        raise ValueError(f"invalid download URL: {media.url}")

    root = Path(dest).expanduser().resolve()
    # Split photos/videos/profile only when dest is not already one of them.
    # The ledger key is derived from `root`, BEFORE the split, so one account
    # keeps a single ledger instead of one per media type.
    subfolder = _split_subfolder(media, root)
    dest = root / subfolder if subfolder else root
    dest.mkdir(parents=True, exist_ok=True)

    filename = media_filename(
        media, filename_template, username=username, date_iso=date_iso,
    )
    out = dest / filename

    if not overwrite:
        # 1. the ledger knows about it under any name
        if ledger is not None and ledger.has(media.post_id, media.index):
            return DownloadOutcome(out, DownloadStatus.SKIPPED)
        # 2. the exact file is already there -> adopt it into the ledger
        if out.exists():
            if ledger is not None:
                ledger.record(media.post_id, media.index, out)
            return DownloadOutcome(out, DownloadStatus.ADOPTED)
        # 3. the same post under a *different* name (extension fix, template
        #    change, date rollover). The ledger starts empty on the first run
        #    after such a change, so without this the whole archive re-downloads.
        if adopt_existing and ledger is not None:
            adopted = find_existing_for_post(dest, media.post_id, media.index)
            if adopted is not None:
                ledger.record(media.post_id, media.index, adopted)
                return DownloadOutcome(adopted, DownloadStatus.ADOPTED)

    # Anti rate-limit: wait cooldown before downloading (port background.js:789-792)
    use_limiter = limiter if limiter is not None else _default_limiter
    # allow disabling globally
    should_wait = rate_limit and use_limiter.enabled
    if should_wait:
        use_limiter.wait()

    close_client = False
    if client is None:
        client = _build_download_client(impersonate=impersonate, headers=CDN_HEADERS)
        close_client = True

    def record_success() -> None:
        if hasattr(use_limiter, "increment"):
            use_limiter.increment()
        if ledger is not None:
            ledger.record(media.post_id, media.index, out)

    try:
        transfer_media(
            client, media.url, media.id, out, headers=CDN_HEADERS,
            stop_on_restriction=stop_on_restriction,
            attempts=_DOWNLOAD_ATTEMPTS, backoff_s=_DOWNLOAD_BACKOFF_S,
            is_transient_error=is_transient_error,
            on_success=record_success,
        )
        return DownloadOutcome(out, DownloadStatus.DOWNLOADED)
    finally:
        if close_client:
            client.close()


def download_profile_pic(
    url: str,
    username: str,
    dest: str | Path,
    *,
    client: StreamClient | None = None,
    impersonate: str | None = None,
    limiter: BatchCooldownLimiter | None = None,
    rate_limit: bool = True,
    filename_template: str | None = None,
    ledger: DownloadLedger | None = None,
    adopt_existing: bool = True,
    stop_on_restriction: bool = False,
    overwrite: bool = False,
    skip_on_403: bool = False,
) -> DownloadOutcome:
    """Download profile pic with id f"{username}_profile"."""
    # Derivar la extension con el mismo criterio que el resto del scraper,
    # para que Media.ext y el archivo escrito coincidan.
    from threadstractormf._internal.scrape.profile import profile_pic_id_from_url
    from threadstractormf._parsing import _guess_ext
    from threadstractormf.models import Media

    ext = _guess_ext(url)
    media = Media(
        id=f"{sanitize_filename(username)}_profile",
        post_id=f"{sanitize_filename(username)}_profile",
        index=1,
        type="image",
        url=url,
        ext=ext,
        file_id=profile_pic_id_from_url(url) or "",
    )
    # profile uses filename_template if given, else {username}_{media_id}.{ext}
    if filename_template:
        return download_media(
            media, dest, client=client, impersonate=impersonate, limiter=limiter,
            rate_limit=rate_limit, filename_template=filename_template, username=username,
            ledger=ledger, adopt_existing=adopt_existing,
            stop_on_restriction=stop_on_restriction, overwrite=overwrite,
        )
    return download_media(
        media, dest, client=client, impersonate=impersonate, limiter=limiter,
        rate_limit=rate_limit, username=username, ledger=ledger,
        adopt_existing=adopt_existing, stop_on_restriction=stop_on_restriction,
        overwrite=overwrite,
    )
