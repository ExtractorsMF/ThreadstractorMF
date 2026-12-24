"""Load CLI cookies and turn local failures into actionable stderr messages."""

from __future__ import annotations

import http.cookiejar
from pathlib import Path
from typing import Any

import typer

from threadstractormf._internal.command.output import err_console
from threadstractormf.auth import load_netscape_cookies

try:  # browser_cookie3 is an optional extra
    from browser_cookie3 import BrowserCookieError as _BrowserCookieError
except ImportError:  # pragma: no cover

    class _BrowserCookieError(Exception):  # type: ignore[no-redef]
        pass


def load_cli_cookies(cookies: Path | None, cookies_from_browser: str | None) -> Any:
    """Validate cookies before any request while preserving CLI error messages."""
    try:
        if cookies_from_browser:
            from threadstractormf.auth import load_from_browser

            return load_from_browser(cookies_from_browser)
        if cookies is not None:
            if not cookies.exists():
                err_console.print(f"[red]cookies file not found: {cookies}[/red]")
                raise typer.Exit(1)
            return load_netscape_cookies(cookies)
        err_console.print(
            "[red]--cookies or --cookies-from-browser required "
            "(gallery-dl compatible)[/red]"
        )
        raise typer.Exit(1)
    except typer.Exit:
        raise
    except (
        http.cookiejar.LoadError,
        OSError,
        ValueError,
        _BrowserCookieError,
    ) as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    except ImportError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
