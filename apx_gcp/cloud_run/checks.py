"""Readiness of a scope: the token exchange, the service account's permissions, the published image, the service's state. Each reads; none changes anything."""

from __future__ import annotations

from action_platform.core.context import Check

from apx_gcp.cloud_run.images import published
from apx_gcp.cloud_run.permissions import missing
from apx_gcp.cloud_run.records import message_of, state_of
from apx_gcp.cloud_run.services import Services
from apx_gcp.cloud_run.spec import Spec
from apx_gcp.shared.account.api import GoogleError
from apx_gcp.shared.account.federation import ServiceAccount

RECONNECT = "run the connection's command in Cloud Shell again"


def credentials_check(account: ServiceAccount) -> Check:
    name = "gcp.credentials"

    try:
        email = account.email if account.token else ""
    except GoogleError as e:
        return Check(name, False, str(e), fix=RECONNECT)

    return Check(name, True, f"acting as {email}")


def permissions_check(account: ServiceAccount, spec: Spec) -> Check:
    name = "gcp.permissions"

    try:
        lacking = missing(account, spec.runtime)
    except GoogleError as e:
        return Check(name, True, f"not tested: {e}", severity="warning")

    if lacking:
        detail = f"{account.email} lacks {', '.join(lacking)}"

        return Check(name, False, detail, fix=RECONNECT)

    return Check(name, True, f"{account.email} may deploy {spec.service}")


def image_check(account: ServiceAccount, spec: Spec) -> Check:
    name = "image.published"
    artifact = spec.artifact

    if artifact is None:
        detail = f"{spec.image} is not in Artifact Registry: not checked"

        return Check(name, True, detail, severity="warning")

    try:
        found = published(account, artifact, spec.version)
    except GoogleError as e:
        if spec.options.image:
            return Check(name, True, f"not checked: {e}", severity="warning")

        return Check(name, False, str(e), fix=RECONNECT)

    if found:
        return Check(name, True, spec.reference)

    return Check(
        name,
        False,
        f"{spec.reference} is not published",
        fix="publish the release: the overlay's docker-publish workflow pushes the tag",
    )


def service_check(services: Services, spec: Spec) -> Check:
    name = "service.state"

    try:
        service = services.get(spec)
    except GoogleError as e:
        return Check(name, False, str(e), fix=RECONNECT)

    if service is None:
        return Check(name, True, "no service yet; the deploy creates it")

    state = state_of(service)

    if state == "deploying":
        return Check(
            name,
            False,
            f"{spec.service} is mid-rollout",
            fix="wait for the running rollout to finish",
        )

    if state == "failed":
        detail = f"the latest revision failed: {message_of(service)}".rstrip(": ")

        return Check(name, True, detail, severity="warning")

    return Check(name, True, f"{spec.service} ready")
