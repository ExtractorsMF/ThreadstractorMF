"""Parse CLI content selection without network or filesystem side effects."""

from __future__ import annotations

VALID_TYPES = frozenset({"posts", "profile"})


def _split_content_values(values: list[str] | None) -> list[str]:
    return [
        token.lower()
        for value in values or []
        for token in str(value).replace(",", " ").split()
    ]


def select_content(
    include: list[str] | None,
    exclude: list[str] | None,
    *,
    profile_pic_only: bool,
) -> tuple[set[str], bool]:
    """Choose post and/or avatar processing; explicit include wins over legacy only."""
    requested = _split_content_values(include)
    rejected = _split_content_values(exclude)
    for kind in requested + rejected:
        if kind not in VALID_TYPES:
            raise ValueError(
                f"unknown content type: {kind!r} (valid: {', '.join(sorted(VALID_TYPES))})"
            )
    warn_precedence = include is not None and profile_pic_only
    if include is not None:
        selected = set(requested)
    elif profile_pic_only:
        selected = {"profile"}
    else:
        selected = set(VALID_TYPES)
    selected.difference_update(rejected)
    return selected, warn_precedence
