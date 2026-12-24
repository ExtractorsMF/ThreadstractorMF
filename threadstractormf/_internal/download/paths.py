"""Pure media subfolder and filename rules; no filesystem side effects."""

from __future__ import annotations

from pathlib import Path

from threadstractormf.models import Media, sanitize_filename

CONTENT_DIRS = frozenset({"photos", "videos", "profile", "posts"})


def _split_subfolder(media: Media, dest: Path) -> str | None:
    """Respect a caller-chosen content directory; otherwise group by media type."""
    if media.id.endswith("_profile"):
        return None if dest.name == "profile" else "profile"
    if dest.name in CONTENT_DIRS:
        return None
    return "videos" if media.type == "video" else "photos"


def media_filename(
    media: Media,
    filename_template: str | None,
    *,
    username: str | None,
    date_iso: str | None,
) -> str:
    """A profile avatar ignores date placeholders but honors other templates."""
    if filename_template:
        if media.id.endswith("_profile") and "{date" in filename_template:
            filename = media.filename(
                template="{username}_profile.{extension}",
                username=username,
                date_iso=date_iso,
            )
        else:
            filename = media.filename(
                template=filename_template, username=username, date_iso=date_iso,
            )
    else:
        filename = media.filename()
    return sanitize_filename(filename)
