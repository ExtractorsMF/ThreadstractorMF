"""XDG persistence for captured GraphQL templates; no browser or API imports."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from threadstractormf._internal.discovery.request_template import RequestTemplate


def cache_root() -> Path:
    base = os.environ.get("XDG_CACHE_HOME")
    if base:
        return Path(base)
    home = Path.home()
    return home / ".cache" if os.name == "posix" else home / "AppData" / "Local"


def cache_path(
    fingerprint: str,
    username: str,
    *,
    subdir: str,
    filename: str,
) -> Path:
    """One private template per session fingerprint and target account."""
    suffix = f".{fingerprint}"
    if username:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "", username)[:40]
        suffix = f".{safe}{suffix}"
    return cache_root() / subdir / f"{filename}{suffix}"


def load_template(path: Path) -> RequestTemplate | None:
    """Treat absent, corrupt and incomplete caches as a miss."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    template = RequestTemplate.from_dict(data)
    return template if template.is_usable() else None


def save_template(template: RequestTemplate, path: Path, *, max_age_days: int) -> None:
    """Write atomically with restrictive permissions; storage is best effort."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
        tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}.tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(template.to_dict(), indent=2))
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except OSError:
        return
    prune_old_templates(path, max_age_days=max_age_days)


def prune_old_templates(keep: Path, *, max_age_days: int) -> None:
    """Only prune old template files, never unrelated entries or directories."""
    cutoff = time.time() - max_age_days * 86400
    try:
        entries = list(keep.parent.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry == keep:
            continue
        try:
            if not entry.is_file():
                continue
            if not entry.name.startswith("request_template.json"):
                continue
            if entry.stat().st_mtime > cutoff:
                continue
            entry.unlink()
        except OSError:
            continue


def clear_template(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass
