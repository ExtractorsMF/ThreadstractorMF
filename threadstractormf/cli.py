"""gallery-dl / yt-dlp style CLI — entry point: threadstractormf."""

from __future__ import annotations

from pathlib import Path

import typer

from threadstractormf import __version__
from threadstractormf._internal.command.auth import (
    _BrowserCookieError as _BrowserCookieError,  # noqa: F401
)
from threadstractormf._internal.command.auth import load_cli_cookies
from threadstractormf._internal.command.output import _count as _count  # noqa: F401
from threadstractormf._internal.command.output import _report_scrape as _report_scrape  # noqa: F401
from threadstractormf._internal.command.output import console, err_console
from threadstractormf._internal.command.run import _execute_scrape
from threadstractormf._internal.command.selection import select_content
from threadstractormf.auth import load_netscape_cookies as load_netscape_cookies  # noqa: F401

app = typer.Typer(
    add_completion=False,
    help="threadstractormf — Threads downloader (post_id naming, gallery-dl cookies)",
)
# stdout carries the "one line per downloaded file" contract that scrapmf counts,
# so nothing printed to it may be wrapped. Rich wraps at the terminal width
# (80 columns when piped), which silently turned a single 600-character CDN URL
# into eight lines and made an orchestrator count eight files instead of one.
# ``soft_wrap=True`` disables that for the lines we emit.


def _version_callback(value: bool) -> None:
    """Print the version and exit.

    Eager and callback-style rather than a plain option in main(): the target
    argument is required, so a plain flag could not run before typer rejected
    the missing argument. A callback with is_eager runs first and exits.
    """
    if value:
        # __version__ is what semantic-release rewrites (version_variables in
        # pyproject.toml), so this can never drift from the released build.
        console.print(f"threadstractormf {__version__}", soft_wrap=True)
        raise typer.Exit()


@app.command()
def main(
    target: str = typer.Argument(..., help="URL https://www.threads.net/@user/media or @username"),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the installed version and exit",
    ),
    cookies: Path | None = typer.Option(
        None, "--cookies", "-c", help="Netscape cookies.txt (gallery-dl compatible)"
    ),
    cookies_from_browser: str | None = typer.Option(
        None,
        "--cookies-from-browser",
        help="brave|chrome|firefox (reads local DB, like gallery-dl)",
    ),
    dest: Path = typer.Option(Path("./dl"), "--dest", "-d", help="Output directory"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Posts limit (default all)"),
    profile_pic_only: bool = typer.Option(False, "--profile-pic-only", help="Profile pic only"),
    photos_only: bool = typer.Option(False, "--photos-only", help="Photos only"),
    videos_only: bool = typer.Option(False, "--videos-only", help="Videos only"),
    include: list[str] | None = typer.Option(
        None, "--include", "-i", help="Content types to fetch: posts, profile. Repeatable."
    ),
    exclude: list[str] | None = typer.Option(
        None, "--exclude", help="Content types to skip: posts, profile."
    ),
    impersonate: str | None = typer.Option(
        None, "--impersonate", help="chrome (requires curl_cffi to be installed)"
    ),
    overwrite: bool = typer.Option(False, "--overwrite", help="Overwrite existing files"),
    no_rate_limit: bool = typer.Option(
        False, "--no-rate-limit", help="Disable anti rate-limit (not recommended)"
    ),
    cooldown: int = typer.Option(
        2000, "--cooldown", help="Cooldown between downloads ms (default 2000, same as extension)"
    ),
    batch_cooldown: int = typer.Option(
        120000, "--batch-cooldown", help="Cooldown every 100 downloads ms (default 120000)"
    ),
    rps: float = typer.Option(0.5, "--rps", help="Requests/s for GraphQL API (default 0.5)"),
    filename_template: str | None = typer.Option(
        None,
        "--filename-template",
        help="Template filename like gallery-dl: {date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}",
    ),
    directory_template: str | None = typer.Option(
        None,
        "--directory-template",
        help="Template directory, e.g. {scrapmf_root}/{category}/{username}/{subcategory}",
    ),
    archive: bool = typer.Option(
        False,
        "--archive",
        help="Keep a ledger of downloads in <dest>/.archive so re-runs skip them",
    ),
    no_adopt_existing: bool = typer.Option(
        False,
        "--no-adopt-existing",
        help="Do not adopt files already on disk under an older name",
    ),
    get_urls: bool = typer.Option(
        False,
        "--get-urls",
        help="Print the media URLs instead of downloading (dry run)",
    ),
    stop_on_restriction: bool = typer.Option(
        False, "--stop-on-restriction",
        help="Fail closed on site restrictions; disable retries and browser fallback",
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Show progress messages (listing/fetching posts)"
    ),
) -> None:
    """Download Threads media by post_id."""
    # normalize @user — supports threads.net and threads.com, URL or @handle
    import re as _re

    if "threads.com" in target or "threads.net" in target:
        m = _re.search(r"/@([^/]+)", target)
        if m:
            username = m.group(1)
        else:
            # fallback: last non-empty segment
            username = target.strip().rstrip("/").split("/")[-1].lstrip("@")
    else:
        username = target.lstrip("@").split("/")[0]
    if not username:
        console.print("[red]Invalid target. Use @username or URL[/red]")
        raise typer.Exit(1)

    # Validate --impersonate before any work. The check otherwise only runs when the
    # first download builds the client, so a typo surfaced minutes later — or
    # never, on a profile with no media.
    if impersonate:
        from threadstractormf._backend import known_impersonate_targets

        if impersonate not in known_impersonate_targets():
            err_console.print(
                f"[red]unknown --impersonate target: {impersonate!r}[/red]\n"
                f"Valid targets include: "
                f"{', '.join(sorted(known_impersonate_targets())[:8])}"
            )
            raise typer.Exit(1)

    cookies_arg = load_cli_cookies(cookies, cookies_from_browser)

    try:
        selected, warn_precedence = select_content(
            include, exclude, profile_pic_only=profile_pic_only
        )
    except ValueError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    if warn_precedence:
        err_console.print(
            "[yellow]warning — --include takes precedence over --profile-pic-only[/yellow]",
            soft_wrap=True,
        )
    if not selected:
        err_console.print("[red]content selection is empty after --exclude[/red]")
        raise typer.Exit(1)

    _execute_scrape(
        username=username,
        cookies_arg=cookies_arg,
        dest=dest,
        limit=limit,
        profile_pic_only=profile_pic_only and include is None,
        photos_only=photos_only,
        videos_only=videos_only,
        impersonate=impersonate,
        overwrite=overwrite,
        no_rate_limit=no_rate_limit,
        cooldown=cooldown,
        batch_cooldown=batch_cooldown,
        rps=rps,
        filename_template=filename_template,
        directory_template=directory_template,
        archive=archive,
        no_adopt_existing=no_adopt_existing,
        get_urls=get_urls,
        stop_on_restriction=stop_on_restriction,
        include_posts="posts" in selected,
        include_profile="profile" in selected,
        explicit_profile_urls=(include is not None or exclude is not None)
        and "profile" in selected,
        verbose=verbose,
    )


if __name__ == "__main__":
    app()
