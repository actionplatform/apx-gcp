"""What every resource the platform makes says about itself, as Google Cloud takes a label value."""

from __future__ import annotations

import re

MANAGED_BY = "action-platform"
LIMIT = 63


def label(value: str) -> str:
    """Lowercase letters, digits, `_` and `-`, at most 63 characters."""
    return re.sub(r"[^a-z0-9_-]+", "-", value.lower())[:LIMIT]


def labels(**values: str) -> dict[str, str]:
    """`ap-<name>` for every value that is not empty, next to who manages the resource."""
    named = {f"ap-{name}": label(value) for name, value in values.items() if value}

    return {"managed-by": MANAGED_BY, **named}
