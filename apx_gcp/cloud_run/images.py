"""Artifact Registry: whether the release's tag was pushed."""

from __future__ import annotations

from urllib.parse import quote

from apx_gcp.shared.account.api import GoogleError
from apx_gcp.shared.account.federation import ServiceAccount

ARTIFACT_REGISTRY = "https://artifactregistry.googleapis.com/v1"


def published(account: ServiceAccount, artifact: dict[str, str], tag: str) -> bool:
    """`artifact` names the location, project, repository and package of the image."""
    path = (
        f"projects/{artifact['project']}/locations/{artifact['location']}"
        f"/repositories/{artifact['repository']}"
        f"/packages/{quote(artifact['package'], safe='')}/tags/{quote(tag, safe='')}"
    )

    try:
        account.call("GET", f"{ARTIFACT_REGISTRY}/{path}")
    except GoogleError as e:
        if e.status == 404:
            return False

        raise

    return True
