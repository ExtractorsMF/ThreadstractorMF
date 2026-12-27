"""Execute a Threads CLI scrape; site-specific scraping stays behind Threadscraper."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import typer

from threadstractormf._internal.command.output import _count, _report_scrape, console, err_console
from threadstractormf._internal.command.paths import resolve_dest
from threadstractormf._internal.scrape.report import ScrapeReport
from threadstractormf.downloader import DownloadStatus


def _execute_scrape(
    username: str,
    cookies_arg: Any,
    dest: Path,
    limit: int | None,
    profile_pic_only: bool,
    photos_only: bool,
    videos_only: bool,
    impersonate: str | None,
    overwrite: bool,
    no_rate_limit: bool,
    cooldown: int,
    batch_cooldown: int,
    rps: float,
    filename_template: str | None,
    directory_template: str | None,
    archive: bool,
    no_adopt_existing: bool,
    get_urls: bool,
    stop_on_restriction: bool = False,
    include_posts: bool = True,
    include_profile: bool = True,
    explicit_profile_urls: bool = False,
    verbose: bool = False,
) -> None:
    from threadstractormf.client import Threadscraper
    from threadstractormf.safety import SiteRestriction

    scraper = Threadscraper(
        cookies=cookies_arg,
        impersonate=impersonate,
        rate_limit=not no_rate_limit,
        cooldown_ms=cooldown,
        cooldown_after_100_ms=batch_cooldown,
        rps=rps,
        archive=archive,
        stop_on_restriction=stop_on_restriction,
    )
    adopt_existing = not no_adopt_existing
    try:
        final_dest = resolve_dest(
            dest, directory_template, username=username,
            profile_pic_only=not include_posts, get_urls=get_urls,
        )
        if profile_pic_only:
            if get_urls:
                profile = scraper.get_profile(username)
                if profile.profile_pic_url:
                    console.print(profile.profile_pic_url, soft_wrap=True)
                return
            out = scraper.download_profile_pic(
                username, final_dest, filename_template=filename_template
            )
            if out.status is DownloadStatus.BLOCKED:
                err_console.print(
                    f"[yellow]  {username}_profile blocked (403): skipped[/yellow]",
                    soft_wrap=True,
                )
                raise typer.Exit(1)
            if not stop_on_restriction or out.status is DownloadStatus.DOWNLOADED:
                console.print(f"[green]profile pic -> {out.path}[/green]", soft_wrap=True)
            return
        if verbose and include_posts:
            err_console.print(f"listing posts for @{username}", soft_wrap=True)
        posts = scraper.get_posts(username, limit=limit) if include_posts else []
        report = scraper.last_report if include_posts else ScrapeReport(limit=limit)

        # Preserve the legacy default: filtered runs skip the implicit avatar.
        is_all = not photos_only and not videos_only and not profile_pic_only
        if include_profile and (is_all or explicit_profile_urls) and not get_urls:
            try:
                outcome = scraper.download_profile_pic(
                    username, final_dest, filename_template=None
                )
                if outcome.status is DownloadStatus.BLOCKED:
                    report.failed += 1
                    err_console.print(
                        f"[yellow]  {username}_profile blocked (403): skipped[/yellow]",
                        soft_wrap=True,
                    )
                else:
                    report.profile_pic = outcome.path is not None
                    if not stop_on_restriction or outcome.status is DownloadStatus.DOWNLOADED:
                        console.print(f"  {username}_profile -> {outcome.path}", soft_wrap=True)
            except Exception:
                pass
        for post in posts:
            for media in post.media:
                if photos_only and media.type != "image":
                    report.filtered += 1
                    continue
                if videos_only and media.type != "video":
                    report.filtered += 1
                    continue
                if get_urls:
                    console.print(media.url, soft_wrap=True)
                    continue
                try:
                    outcome = scraper.download(
                        media,
                        final_dest,
                        overwrite=overwrite,
                        filename_template=filename_template,
                        username=username,
                        date_iso=post.datetime_iso,
                        adopt_existing=adopt_existing,
                    )
                    _count(outcome, report)
                    if outcome.status is DownloadStatus.BLOCKED:
                        err_console.print(
                            f"[yellow]  {media.id} blocked (403): skipped[/yellow]",
                            soft_wrap=True,
                        )
                    elif not stop_on_restriction or outcome.status is DownloadStatus.DOWNLOADED:
                        console.print(f"  {media.id} -> {outcome.path}", soft_wrap=True)
                except Exception as exc:
                    report.failed += 1
                    err_console.print(f"[yellow]  {media.id} failed: {exc}[/yellow]")
        if get_urls and include_profile and explicit_profile_urls:
            try:
                profile = scraper.get_profile(username)
                if profile.profile_pic_url:
                    console.print(profile.profile_pic_url, soft_wrap=True)
            except Exception as exc:
                err_console.print(f"[yellow]  profile pic failed: {exc}[/yellow]")
        if not get_urls:
            _report_scrape(report)
    except SiteRestriction as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    except Exception as exc:
        msg = str(exc)
        if "Executable doesn't exist" in msg and "playwright" in msg.lower():
            err_console.print(
                "[red]Playwright browser is missing.[/red] "
                "Threadstractor needs it for GraphQL template capture / DOM fallback.\n"
                "Install it once with:\n"
                "  uv run python -m playwright install chromium\n"
                "Then retry. If you only need to load browser cookies, "
                "use --cookies cookies.txt (or keep --cookies-from-browser, "
                "which uses browser-cookie3).",
                soft_wrap=True,
            )
            raise typer.Exit(1) from exc
        raise
    finally:
        scraper.close()
