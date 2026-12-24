"""Resolve CLI directory templates without escaping a relative destination."""

from __future__ import annotations

from pathlib import Path

import typer

from threadstractormf._internal.command.output import err_console
from threadstractormf.template import render_directory


def resolve_dest(
    dest: Path,
    directory_template: str | None,
    *,
    username: str,
    profile_pic_only: bool,
    get_urls: bool,
) -> Path:
    """Return the output directory; a dry run never creates it."""
    if not directory_template:
        return dest
    subcategory = "profile" if profile_pic_only else "posts"
    rendered = render_directory(
        directory_template, username=username, category="threads", subcategory=subcategory
    )
    if rendered.startswith("/"):
        final_dest = Path(rendered)
    else:
        final_dest = dest / rendered if rendered else dest
    if not rendered.startswith("/"):
        root_dir = dest.expanduser().resolve()
        if not final_dest.resolve().is_relative_to(root_dir):
            err_console.print(
                f"[red]--directory-template resolves outside --dest: "
                f"{final_dest.resolve()} (escapes {root_dir})[/red]"
            )
            raise typer.Exit(1)
    if not get_urls:
        final_dest.mkdir(parents=True, exist_ok=True)
    return final_dest
