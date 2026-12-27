"""Template rendering for filenames — compatible with gallery-dl / scrapmf.

Supports variables: {post_id}, {media_id}, {username}, {category}, {subcategory},
{extension}, {date:%Y-%m-%d}, {num}, {num:02d}, {version}, {file_id}
and configurable ordering: "{date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}" (chronological)
or "{post_id}_{num:02d}.{extension}" (post_id only).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from threadstractormf.models import sanitize_filename

_TOKEN_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)(?::([^}]+))?\}")


def _format_date(dt: datetime, fmt: str | None) -> str:
    if fmt:
        try:
            return dt.strftime(fmt)
        except Exception:
            return dt.strftime("%Y-%m-%d")
    return dt.strftime("%Y-%m-%d")


def _format_num(num: int, fmt: str | None) -> str:
    if fmt:
        try:
            width_match = re.search(r"0?(\d+)d", fmt)
            if width_match:
                return str(num).zfill(int(width_match.group(1)))
        except Exception:
            pass
    return str(num)


def render_filename(
    template: str,
    *,
    post_id: str,
    media_id: str,
    username: str,
    category: str = "threads",
    subcategory: str = "posts",
    extension: str = "jpg",
    num: int = 1,
    date_iso: str | None = None,
    version: str = "",
    file_id: str = "",
) -> str:
    # parse date
    dt: datetime | None = None
    if date_iso:
        try:
            dt = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
        except Exception:
            dt = None
    if dt is None:
        dt = datetime.now(timezone.utc)

    # Replace all supported placeholders in a single pass. Sequential
    # str.replace calls would re-substitute tokens that came from user values
    # (for example a username containing "{extension}").
    replacements = {
        "post_id": post_id,
        "media_id": media_id,
        "username": username,
        "category": category,
        "subcategory": subcategory,
        "extension": extension.lstrip("."),
        "ext": extension.lstrip("."),
        "version": version,
        "file_id": file_id,
    }

    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        fmt = m.group(2)
        if name == "date":
            return _format_date(dt, fmt)
        if name == "num":
            return _format_num(num, fmt)
        if fmt is None and name in replacements:
            return replacements[name]
        return m.group(0)

    return _TOKEN_RE.sub(repl, template)


def render_directory(
    template_parts: list[str] | str,
    *,
    username: str,
    category: str = "threads",
    subcategory: str = "posts",
    scrapmf_root: str = "default",
) -> str:
    if isinstance(template_parts, str):
        parts = [template_parts]
    else:
        parts = template_parts
    # {username} comes from the CLI target, which the user types. It must be
    # reduced to a single harmless path component: otherwise
    # `--directory-template "{username}"` with the target `@..` resolves the
    # destination to the parent of --dest, and files land outside it silently.
    #
    # sanitize_filename is reused rather than a second filter being written, so
    # "untrusted text" has one definition in this package. It maps ".." and "."
    # to "", turns slashes into "_", and collapses runs of underscores.
    safe_user = sanitize_filename(username)
    replacements = {
        "username": safe_user,
        "user": safe_user,
        # {category}, {subcategory} and {scrapmf_root} are internal fixed values
        # or orchestrator-supplied, so they are left alone: sanitising them would
        # change the documented scrapmf layout for no gain.
        "category": category,
        "subcategory": subcategory,
        "scrapmf_root": scrapmf_root,
        # legacy alias kept for existing templates
        "scarpmf_root": scrapmf_root,
    }

    def repl(m: re.Match[str]) -> str:
        if m.group(2) is None and m.group(1) in replacements:
            return replacements[m.group(1)]
        return m.group(0)

    out: list[str] = []
    for p in parts:
        out.append(_TOKEN_RE.sub(repl, p))
    return "/".join(out)
