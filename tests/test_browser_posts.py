"""Pure browser-result conversion does not require a real Playwright session."""

from threadstractormf._internal.scrape.browser_posts import (
    append_rendered_posts,
    merge_captured_videos,
)

IMAGE = "https://scontent.cdninstagram.com/v/t51.1/a.jpg?x=1"
VIDEO = "https://scontent.cdninstagram.com/v/t51.1/a.mp4?x=1"


def test_rendered_posts_filter_owner_urls_and_duplicate_permalinks():
    seen = set()
    posts = []
    own = "https://www.threads.com/@User/post/ABC"
    rows = [
        {
            "permalink": "https://www.threads.com/@other/post/X",
            "datetime": "",
            "media_urls": [IMAGE],
        },
        {"permalink": own, "datetime": "2025-01-01T00:00:00Z",
         "media_urls": [IMAGE, "https://scontent.cdninstagram.com.evil.test/x.mp4"]},
        {"permalink": own, "datetime": "2025-01-01T00:00:00Z", "media_urls": [IMAGE]},
    ]

    append_rendered_posts(rows, "user", seen, posts, limit=None)

    assert len(posts) == 1
    assert posts[0].id == "ABC"
    assert [media.id for media in posts[0].media] == ["ABC_1"]
    assert seen == {own}


def test_xhr_video_merge_keeps_existing_bases_and_adds_new_media():
    posts = []
    append_rendered_posts(
        [{"permalink": "https://www.threads.com/@user/post/ABC",
          "datetime": "", "media_urls": [IMAGE]}],
        "user", set(), posts, limit=None,
    )
    captured = [{"payload": {"code": "ABC", "video_versions": [
        {"url": VIDEO}, {"url": VIDEO.split("?")[0] + "?x=2"},
    ]}}]

    merge_captured_videos(posts, captured)

    assert [(media.id, media.type) for media in posts[0].media] == [
        ("ABC", "image"), ("ABC_2", "video"),
    ]
