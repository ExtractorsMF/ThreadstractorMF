"""Threads CLI selection agrees with the common plugin flow without TikTok content."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from threadstractormf._internal.command.selection import select_content
from threadstractormf.api import ScrapeReport
from threadstractormf.cli import app
from threadstractormf.downloader import DownloadOutcome, DownloadStatus
from threadstractormf.models import Media, Post, Profile

POST_URL = "https://scontent.cdninstagram.com/v/t51.1/a.jpg?x=1"
AVATAR_URL = "https://scontent.cdninstagram.com/v/t51.2885-19/av.jpg"


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    from threadstractormf import client

    calls: list[str] = []

    class FakeScraper:
        def __init__(self, **kwargs):
            self.last_report = ScrapeReport(posts=1, media=1)

        def get_posts(self, username, *, limit=None):
            calls.append("posts")
            return [Post(
                id="P1", permalink="https://www.threads.com/@user/post/P1",
                username=username, media=[
                    Media(
                        id="P1", post_id="P1", index=1, type="image",
                        url=POST_URL, ext="jpg",
                    )
                ],
            )]

        def get_profile(self, username):
            calls.append("profile")
            return Profile(username=username, profile_pic_url=AVATAR_URL)

        def download(self, *args, **kwargs):
            raise AssertionError("dry run must not download posts")

        def download_profile_pic(self, *args, **kwargs):
            raise AssertionError("dry run must not download the avatar")

        def close(self):
            calls.append("close")

    monkeypatch.setattr(client, "Threadscraper", FakeScraper)
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    def invoke(*args):
        calls.clear()
        return CliRunner().invoke(
            app, ["--cookies", str(cookies), "--dest", str(tmp_path / "dl"),
                  "--get-urls", *args, "@user"]
        )

    return invoke, calls


@pytest.mark.parametrize(
    ("options", "expected_urls", "expected_calls"),
    [
        ((), [POST_URL], ["posts", "close"]),
        (("--include", "posts"), [POST_URL], ["posts", "close"]),
        (("--exclude", "profile"), [POST_URL], ["posts", "close"]),
        (("--include", "profile"), [AVATAR_URL], ["profile", "close"]),
        (("--exclude", "posts"), [AVATAR_URL], ["profile", "close"]),
        (("-i", "posts,profile"), [POST_URL, AVATAR_URL], ["posts", "profile", "close"]),
        (("-i", "posts", "-i", "profile"), [POST_URL, AVATAR_URL],
         ["posts", "profile", "close"]),
        (("--profile-pic-only",), [AVATAR_URL], ["profile", "close"]),
    ],
)
def test_content_selection_in_dry_run(plugin, options, expected_urls, expected_calls):
    invoke, calls = plugin
    result = invoke(*options)
    assert result.exit_code == 0, result.output
    assert result.stdout.strip().splitlines() == expected_urls
    assert calls == expected_calls


def test_explicit_include_overrides_legacy_avatar_only(plugin):
    invoke, calls = plugin
    result = invoke("--profile-pic-only", "--include", "posts")
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == POST_URL
    assert "warning — --include takes precedence" in result.stderr
    assert calls == ["posts", "close"]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (("--include", "stories"), "unknown content type: 'stories'"),
        (("--exclude", "posts,profile"), "content selection is empty"),
        (("--include", "profile", "--exclude", "profile"), "content selection is empty"),
    ],
)
def test_invalid_selection_fails_before_scraping(plugin, options, message):
    invoke, calls = plugin
    result = invoke(*options)
    assert result.exit_code != 0
    assert message in result.stderr
    assert calls == []


def test_verbose_is_stderr_only(plugin):
    invoke, _ = plugin
    result = invoke("--include", "posts", "-v")
    assert result.exit_code == 0, result.output
    assert result.stdout.strip().splitlines() == [POST_URL]
    assert "listing posts" in result.stderr


def test_content_selection_is_pure():
    assert select_content([" POSTS,profile "], None, profile_pic_only=False) == (
        {"posts", "profile"}, False
    )


def test_explicit_profile_only_downloads_avatar_and_reports_without_posts(
    plugin, tmp_path, monkeypatch,
):
    from threadstractormf import client

    calls = plugin[1]

    class ProfileScraper:
        def __init__(self, **kwargs):
            self.last_report = ScrapeReport()

        def get_posts(self, username, *, limit=None):
            raise AssertionError("profile selection must not scrape posts")

        def download_profile_pic(self, username, dest, **kwargs):
            calls.append("avatar")
            return DownloadOutcome(dest / "profile" / "avatar.jpg", DownloadStatus.DOWNLOADED)

        def close(self):
            calls.append("close")

    monkeypatch.setattr(client, "Threadscraper", ProfileScraper)
    cookies = tmp_path / "cookies.txt"
    result = CliRunner().invoke(
        app, ["--cookies", str(cookies), "--include", "profile",
              "--dest", str(tmp_path / "dl"), "@user"]
    )
    assert result.exit_code == 0, result.output
    assert result.stdout.strip().endswith("profile/avatar.jpg")
    assert "summary — posts: 0" in result.stderr
    assert calls == ["avatar", "close"]


def test_safe_mode_reports_only_new_avatar_bytes(plugin, tmp_path, monkeypatch):
    from threadstractormf import client

    class AlreadyOnDisk:
        def __init__(self, **kwargs):
            self.last_report = ScrapeReport()

        def download_profile_pic(self, username, dest, **kwargs):
            return DownloadOutcome(dest / "profile" / "avatar.jpg", DownloadStatus.SKIPPED)

        def close(self):
            pass

    monkeypatch.setattr(client, "Threadscraper", AlreadyOnDisk)
    result = CliRunner().invoke(
        app, ["--cookies", str(tmp_path / "cookies.txt"),
              "--profile-pic-only", "--stop-on-restriction", "@user"]
    )
    assert result.exit_code == 0, result.output
    assert result.stdout == ""
