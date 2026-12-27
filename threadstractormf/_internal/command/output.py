"""CLI output: media lines go to stdout, summaries and warnings to stderr."""

from __future__ import annotations

from rich.console import Console

from threadstractormf._internal.scrape.report import ScrapeReport
from threadstractormf.downloader import DownloadOutcome, DownloadStatus

console = Console()
err_console = Console(stderr=True)


def _count(outcome: DownloadOutcome, report: ScrapeReport) -> None:
    """Tally a media outcome (the avatar is reported separately)."""
    if outcome.status is DownloadStatus.DOWNLOADED:
        report.downloaded += 1
    elif outcome.status is DownloadStatus.BLOCKED:
        report.failed += 1
    else:
        report.skipped += 1


def _report_scrape(report: ScrapeReport) -> None:
    """Report actual scrape coverage, including fallback uncertainty."""
    parts = [
        f"posts: {report.posts}",
        f"media: {report.media}",
        f"downloaded: {report.downloaded}",
        f"skipped: {report.skipped}",
    ]
    if report.filtered:
        parts.append(f"filtered: {report.filtered}")
    parts.append(f"failed: {report.failed}")
    if report.profile_pic:
        parts.append("profile pic: 1")
    if not report.downloaded and report.skipped:
        err_console.print(
            f"note — nothing was downloaded because all {report.skipped} "
            "file(s) were already on disk.",
            soft_wrap=True,
        )
    if report.no_media:
        parts.append(f"without media: {report.no_media}")
    if report.reposts_skipped:
        parts.append(f"reposts excluded: {report.reposts_skipped}")
    if report.unparsed:
        parts.append(f"unparseable: {report.unparsed}")
    err_console.print("summary — " + " | ".join(parts), soft_wrap=True)

    if report.api_error:
        err_console.print(
            f"warning — the API did not respond as expected: {report.api_error}",
            soft_wrap=True,
        )
    if report.used_fallback:
        msg = (
            "warning — the browser fallback was used: it is slower than the "
            "API, but it reads the public profile in full."
        )
        if report.fallback_reason:
            msg += f" It stopped because {report.fallback_reason}."
        err_console.print(msg, soft_wrap=True)
    elif report.truncated:
        err_console.print(
            f"warning — the walk stopped before exhausting the profile "
            f"({report.stop_reason or 'unknown reason'}).",
            soft_wrap=True,
        )
    if report.failed:
        err_console.print(
            f"warning — {report.failed} media item(s) could not be downloaded.",
            soft_wrap=True,
        )
