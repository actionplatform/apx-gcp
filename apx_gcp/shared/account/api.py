"""HTTPS to Google's REST APIs: JSON in and out, Google's own message on failure and never a token in it."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx
from action_platform.core.exception import ActionPlatformError

TIMEOUT = 30
LIMIT = 500
Record = dict[str, Any]
Request = Callable[..., Record]


class GoogleError(ActionPlatformError):
    """`status` is the HTTP status, 0 when nothing answered."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def request(
    method: str,
    url: str,
    token: str = "",
    body: Record | None = None,
    form: Mapping[str, str] | None = None,
    query: Mapping[str, Any] | None = None,
) -> Record:
    parts = urlsplit(url)
    where = f"{method} {parts.netloc}{parts.path}"
    headers = {"authorization": f"Bearer {token}"} if token else {}

    try:
        answer = httpx.request(
            method,
            url,
            headers=headers,
            json=body,
            data=form,
            params=query,
            timeout=TIMEOUT,
        )
    except httpx.HTTPError as e:
        raise GoogleError(0, f"{where} unreachable: {type(e).__name__}") from e

    if answer.is_error:
        raise GoogleError(
            answer.status_code,
            f"{where} answered {answer.status_code}: {reason(answer)}",
        )

    if not answer.content.strip():
        return {}

    try:
        found = answer.json()
    except ValueError as e:
        raise GoogleError(0, f"{where} answered something that is not JSON") from e

    return found if isinstance(found, dict) else {}


def reason(answer: httpx.Response) -> str:
    """`error.message` of the REST APIs, `error_description` of STS."""
    try:
        data = answer.json()
    except ValueError:
        return answer.text.strip()[:LIMIT] or "no detail"

    problem = data.get("error") if isinstance(data, dict) else None

    if isinstance(problem, dict):
        found = problem.get("message") or problem.get("status") or "no detail"

        return str(found)[:LIMIT]

    if problem:
        return f"{problem}: {data.get('error_description') or 'no detail'}"[:LIMIT]

    return "no detail"


def pages(ask: Callable[[Record], Record], key: str, **query: Any) -> Iterator[Record]:
    """Every row under `key` of a list call, page after page."""
    asked: Record = dict(query)

    while True:
        answer = ask(asked)

        yield from answer.get(key) or []

        following = answer.get("nextPageToken")

        if not following:
            return

        asked = {**query, "pageToken": following}
