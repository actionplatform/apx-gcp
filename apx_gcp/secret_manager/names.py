"""What a secret is called: `<stem>-<app>-<scope>-<hash>-<NAME>`. The stem is the organization's on its platform, which the service account's condition matches; the hash of the whole app and scope keeps two of them apart where the readable part is cut or ambiguous."""

from __future__ import annotations

import hashlib
import re

from action_platform.core.secrets import SecretBackendError, SecretRef

NAME = re.compile(r"[A-Za-z0-9_-]+")
READABLE = 48
HASH = 12
LIMIT = 255


def prefix_of(stem: str, app: str, scope: str) -> str:
    """What every value of `app` in `scope` starts with."""
    readable = re.sub(r"[^a-z0-9]+", "-", f"{app}-{scope}".lower())[:READABLE]
    digest = hashlib.sha256(f"{app}/{scope}".encode()).hexdigest()[:HASH]

    return f"{stem}-{readable.strip('-')}-{digest}-"


def checked(ref: SecretRef) -> None:
    if not NAME.fullmatch(ref.name):
        raise SecretBackendError(
            f"the name {ref.name!r} cannot be part of a secret's id: "
            "letters, digits, '-' and '_' only"
        )


def name_of(stem: str, ref: SecretRef) -> str:
    checked(ref)
    name = prefix_of(stem, ref.app, ref.scope) + ref.name

    if len(name) > LIMIT:
        raise SecretBackendError(
            f"the name of {ref.name[:40]}… makes a secret id over {LIMIT} characters"
        )

    return name
