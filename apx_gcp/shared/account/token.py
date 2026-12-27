"""The platform's OIDC token as the plugin reads it, unverified: Google is who checks it."""

from __future__ import annotations

import base64
import json
from typing import Any


def claims(token: str) -> dict[str, Any]:
    try:
        body = token.split(".")[1]
        found = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (IndexError, ValueError):
        return {}

    return found if isinstance(found, dict) else {}


def subject_of(token: str) -> str:
    return str(claims(token).get("sub") or "")
