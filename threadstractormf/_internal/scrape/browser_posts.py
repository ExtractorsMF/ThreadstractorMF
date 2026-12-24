"""Convert rendered Threads posts and captured XHR videos into media models."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from threadstractormf._internal.download.media_url import is_valid_media_url
from threadstractormf._parsing import _guess_ext, _walk_xhr_videos
from threadstractormf.models import Media, Post, extract_post_id


def append_rendered_posts(
    data: list[dict[str, Any]],
    username: str,
    seen_permalinks: set[str],
    posts: list[Post],
    limit: int | None,
) -> None:
    """Only emit target-owned posts once; retain the original media numbering."""
    target = f"/@{username.lower()}/"
    for entry in data:
        permalink = entry["permalink"]
        if target not in permalink.lower() or permalink in seen_permalinks:
            continue
        seen_permalinks.add(permalink)
        post_id = extract_post_id(permalink)
        if not post_id:
            continue
        urls = entry["media_urls"]
        medias: list[Media] = []
        for index, url in enumerate(urls, start=1):
            if not is_valid_media_url(url):
                continue
            ext = _guess_ext(url)
            medias.append(
                Media(
                    id=post_id if len(urls) == 1 else f"{post_id}_{index}",
                    post_id=post_id,
                    index=index,
                    type="video" if ext == "mp4" else "image",
                    url=url,
                    ext=ext,
                )
            )
        if not medias:
            continue
        posts.append(
            Post(
                id=post_id,
                permalink=permalink,
                username=username,
                datetime_iso=entry["datetime"],
                media=medias,
            )
        )
        if limit is not None and len(posts) >= limit:
            break


def merge_captured_videos(posts: list[Post], captured: list[Any]) -> None:
    """XHR media may contain late video URLs absent from the rendered HTML."""
    videos: dict[str, list[str]] = defaultdict(list)
    for payload in captured:
        _walk_xhr_videos(payload, videos)
    for post in posts:
        existing = {media.url.split("?")[0] for media in post.media}
        for url in videos.get(post.id, []):
            base = url.split("?")[0]
            if base in existing:
                continue
            existing.add(base)
            ext = _guess_ext(url)
            index = len(post.media) + 1
            post.media.append(
                Media(
                    id=f"{post.id}_{index}",
                    post_id=post.id,
                    index=index,
                    type="video" if ext == "mp4" else "image",
                    url=url,
                    ext=ext,
                )
            )
