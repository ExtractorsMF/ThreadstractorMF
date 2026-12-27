"""Characterization tests for ScrapMF's Threads provider contract.

The provider passes the URL as the final argument, may supply
--stop-on-restriction, --archive and templates, and reads one stdout line per
reported media. Keep these tests offline.
"""

from typer.testing import CliRunner

from threadstractormf.api import ScrapeReport
from threadstractormf.cli import app
from threadstractormf.downloader import DownloadOutcome, DownloadStatus
from threadstractormf.models import Media, Post, Profile
from threadstractormf.safety import SiteRestriction


def _post(post_id: str = "DTW9smxkdkK") -> Post:
    return Post(
        id=post_id,
        permalink=f"https://www.threads.net/@person/post/{post_id}",
        username="person",
        datetime_iso="2024-01-02T00:00:00+00:00",
        media=[
            Media(
                id=post_id,
                post_id=post_id,
                index=1,
                type="image",
                url=f"https://cdn.threads.net/{post_id}.jpg",
                ext="jpg",
            )
        ],
    )


def _make_plugin(monkeypatch, *, status=DownloadStatus.DOWNLOADED, restriction=None):
    from threadstractormf import client

    instances = []

    class OfflineScraper:
        def __init__(self, cookies, **kwargs):
            self.cookies = cookies
            self.options = kwargs
            self.last_report = ScrapeReport()
            self.calls = []
            self.status = status
            self.restriction = restriction
            instances.append(self)

        def get_posts(self, username, *, limit=None, exclude_reposts=True):
            self.calls.append(("posts", username, limit, exclude_reposts))
            self.last_report.posts = 1
            self.last_report.media = 1
            return [_post()]

        def get_profile(self, username):
            self.calls.append(("profile", username))
            return Profile(
                username=username,
                profile_pic_url="https://cdn.threads.net/avatar.jpg",
            )

        def download(self, media, dest, **kwargs):
            self.calls.append(("download", media.id, dest, kwargs))
            if self.restriction:
                raise self.restriction
            return DownloadOutcome(dest / "photos" / "DTW9smxkdkK.jpg", self.status)

        def download_profile_pic(self, username, dest, **kwargs):
            self.calls.append(("avatar", username, dest, kwargs))
            if self.restriction:
                raise self.restriction
            return DownloadOutcome(dest / "profile" / "person_profile.jpg", self.status)

        def close(self):
            self.calls.append(("close",))

    monkeypatch.setattr(client, "Threadscraper", OfflineScraper)
    return instances


def _invoke(tmp_path, *args):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    return CliRunner().invoke(
        app, ["--cookies", str(cookies), "--dest", str(tmp_path / "dl"), *args]
    )


def test_scrapmf_profile_invocation_and_stdout(tmp_path, monkeypatch):
    instances = _make_plugin(monkeypatch)
    result = _invoke(
        tmp_path,
        "--archive",
        "--cooldown",
        "2000",
        "--rps",
        "0.50",
        "--batch-cooldown",
        "60000",
        "--filename-template",
        "{date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}",
        "--directory-template",
        "person/threads/{username}/posts",
        "--stop-on-restriction",
        "https://www.threads.net/@person",
    )

    assert result.exit_code == 0, result.output
    scraper = instances[0]
    assert scraper.options["archive"] is True
    assert scraper.options["stop_on_restriction"] is True
    assert scraper.options["cooldown_ms"] == 2000
    assert scraper.options["rps"] == 0.5
    assert scraper.options["cooldown_after_100_ms"] == 60000
    assert [c[0] for c in scraper.calls if c[0] in {"posts", "avatar"}] == ["posts", "avatar"]
    download = next(c for c in scraper.calls if c[0] == "download")
    assert download[3]["filename_template"] == "{date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}"
    assert download[3]["date_iso"] == "2024-01-02T00:00:00+00:00"
    assert "DTW9smxkdkK -> " in result.stdout
    assert "summary — " in result.stderr
    assert "downloaded: 1" in result.stderr
    assert scraper.calls[-1] == ("close",)


def test_version_is_eager(tmp_path):
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip().startswith("threadstractormf ")


def test_get_urls_dry_run(tmp_path, monkeypatch):
    instances = _make_plugin(monkeypatch)
    result = _invoke(tmp_path, "--get-urls", "--include", "posts,profile", "https://www.threads.net/@person")

    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [
        "https://cdn.threads.net/DTW9smxkdkK.jpg",
        "https://cdn.threads.net/avatar.jpg",
    ]
    assert not any(c[0] in {"download", "avatar"} for c in instances[0].calls)


def test_include_precedence_warns(tmp_path, monkeypatch):
    _make_plugin(monkeypatch)
    result = _invoke(
        tmp_path,
        "--include",
        "posts",
        "--profile-pic-only",
        "https://www.threads.net/@person",
    )
    assert result.exit_code == 0, result.output
    assert "takes precedence" in result.stderr


def test_stop_on_restriction_fails_closed(tmp_path, monkeypatch):
    instances = _make_plugin(monkeypatch, restriction=SiteRestriction("challenge_required"))
    result = _invoke(tmp_path, "--stop-on-restriction", "https://www.threads.net/@person")
    assert result.exit_code == 1
    assert "challenge_required" in result.stderr
    assert instances[0].calls[-1] == ("close",)


def test_template_supports_version_and_file_id():
    from threadstractormf.models import Media

    media = Media(
        id="abc_1",
        post_id="abc",
        index=1,
        type="image",
        url="https://cdn.threads.net/a.jpg",
        ext="jpg",
    )
    name = media.filename(
        template="{post_id}_{version}_{file_id}.{extension}",
        username="person",
        version="v1",
        file_id="f99",
    )
    assert name == "abc_v1_f99.jpg"
