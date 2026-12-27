"""Once Cloud Run reports the revision ready, the service has to answer: a GET on its health route, retried while the first instance starts."""

from __future__ import annotations

import time

import httpx

ATTEMPTS = 12
PAUSE = 5
TIMEOUT = 15


def status_of(url: str) -> int:
    """The status of a GET on `url`; 0 when nothing answered."""
    try:
        return httpx.get(url, timeout=TIMEOUT, follow_redirects=True).status_code
    except httpx.HTTPError:
        return 0


def problem_at(url: str) -> str | None:
    """None when `url` answers 2xx in time; otherwise what it did instead."""
    last = "no answer"

    for attempt in range(ATTEMPTS):
        status = status_of(url)

        if 200 <= status < 300:
            return None

        last = f"answered {status}" if status else "no answer"

        if attempt < ATTEMPTS - 1:
            time.sleep(PAUSE)

    return f"{url} {last} after {ATTEMPTS * PAUSE}s"
