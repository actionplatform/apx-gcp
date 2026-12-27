"""What the service account may do, asked with its own token through `testIamPermissions`: on the project for Cloud Run, on the organization's runtime service account for `actAs`."""

from __future__ import annotations

from collections.abc import Sequence

from apx_gcp.shared.account.api import GoogleError
from apx_gcp.shared.account.federation import ServiceAccount

RESOURCE_MANAGER = "https://cloudresourcemanager.googleapis.com/v1"
IAM = "https://iam.googleapis.com/v1"
ACT_AS = "iam.serviceAccounts.actAs"
DEPLOY = (
    "run.operations.get",
    "run.revisions.get",
    "run.revisions.list",
    "run.services.create",
    "run.services.delete",
    "run.services.get",
    "run.services.setIamPolicy",
    "run.services.update",
)


def missing(account: ServiceAccount, runtime: str) -> list[str]:
    """The permissions a deploy needs that the service account lacks."""
    project = f"{RESOURCE_MANAGER}/projects/{account.project.id}"
    lacking = lacks(account, project, DEPLOY)

    try:
        acting = lacks(account, f"{IAM}/projects/-/serviceAccounts/{runtime}", [ACT_AS])
    except GoogleError as e:
        if e.status != 404:
            raise

        acting = [ACT_AS]

    return [*lacking, *acting]


def lacks(account: ServiceAccount, resource: str, wanted: Sequence[str]) -> list[str]:
    answer = account.call(
        "POST", f"{resource}:testIamPermissions", {"permissions": list(wanted)}
    )
    granted = answer.get("permissions") or []

    return [permission for permission in wanted if permission not in granted]
