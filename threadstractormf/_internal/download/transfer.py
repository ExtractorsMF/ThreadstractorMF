"""Bounded CDN transfer; commit only completed streams to the final path."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path

from threadstractormf._backend import StreamClient


def transfer_media(
    client: StreamClient,
    url: str,
    media_id: str,
    out: Path,
    *,
    headers: dict[str, str],
    stop_on_restriction: bool,
    attempts: int,
    backoff_s: tuple[float, ...],
    is_transient_error: Callable[[BaseException], bool],
    on_success: Callable[[], None],
) -> None:
    """Retry ordinary transient errors; safe mode makes exactly one attempt."""
    tmp = out.with_name(out.name + ".part")
    last_exc: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            with client.stream("GET", url, headers=headers) as response:
                if stop_on_restriction:
                    from threadstractormf.safety import check_response

                    check_response(response, media=True)
                response.raise_for_status()
                with tmp.open("wb") as stream:
                    for chunk in response.iter_bytes(chunk_size=8192):
                        stream.write(chunk)
            tmp.replace(out)
            on_success()
            return
        except Exception as exc:
            last_exc = exc
            tmp.unlink(missing_ok=True)
            if not stop_on_restriction and attempt < attempts and is_transient_error(exc):
                wait_s = backoff_s[min(attempt - 1, len(backoff_s) - 1)]
                print(
                    f"  {media_id} retrying ({attempt}/{attempts - 1}) after "
                    f"{wait_s:.0f}s: {exc}",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(wait_s)
                continue
            raise
    raise RuntimeError("download loop exited without result") from last_exc
