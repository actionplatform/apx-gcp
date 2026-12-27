"""Services and revisions as the Cloud Run Admin API v2 writes them: the one a deploy asks for, and what one answered says."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from apx_gcp.cloud_run.spec import Spec
from apx_gcp.shared.account.api import Record
from apx_gcp.shared.naming.labels import labels

LATEST = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
REVISION = "TRAFFIC_TARGET_ALLOCATION_TYPE_REVISION"
SUCCEEDED = "CONDITION_SUCCEEDED"
FAILED = "CONDITION_FAILED"
OUTPUT_ONLY = {
    "uid",
    "generation",
    "createTime",
    "updateTime",
    "deleteTime",
    "expireTime",
    "creator",
    "lastModifier",
    "observedGeneration",
    "terminalCondition",
    "conditions",
    "latestReadyRevision",
    "latestCreatedRevision",
    "trafficStatuses",
    "uri",
    "urls",
    "reconciling",
    "satisfiesPzs",
    "threatDetectionEnabled",
}


def desired(spec: Spec, variables: Mapping[str, str]) -> Record:
    """The whole service a deploy asks for: the release's image on the scope, `variables` over the target's own, every request to the newest revision."""
    env = {**spec.options.env, **variables}
    named = labels(
        platform=spec.owner.platform,
        organization=spec.owner.organization,
        app=spec.app,
        scope=spec.scope,
    )

    return {
        "name": spec.name,
        "labels": named,
        "ingress": "INGRESS_TRAFFIC_ALL",
        "invokerIamDisabled": spec.options.public,
        "template": {
            "labels": {**named, **labels(version=spec.version)},
            "serviceAccount": spec.runtime,
            "containers": [
                {
                    "image": spec.reference,
                    "ports": [{"containerPort": spec.options.port}],
                    "env": [{"name": k, "value": v} for k, v in env.items()],
                }
            ],
        },
        "traffic": [{"type": LATEST, "percent": 100}],
    }


def shifted(service: Record, shares: list[tuple[str, int]]) -> Record:
    """`service` as it runs, its requests split between the revisions of `shares`."""
    kept = {k: v for k, v in service.items() if k not in OUTPUT_ONLY}
    traffic = [
        {"type": REVISION, "revision": revision, "percent": percent}
        for revision, percent in shares
        if percent
    ]

    return {**kept, "traffic": traffic}


def short(revision: Any) -> str:
    return str(revision or "").rsplit("/", 1)[-1]


def serving(service: Record | None) -> list[tuple[str, int]]:
    """Each revision that takes requests and its share, largest first; a `LATEST` entry resolved to the newest ready revision."""
    service = service or {}
    shares: dict[str, int] = {}

    for row in service.get("trafficStatuses") or []:
        latest = service.get("latestReadyRevision") if row.get("type") == LATEST else ""
        name = short(row.get("revision") or latest)
        percent = int(row.get("percent") or 0)

        if name and percent:
            shares[name] = shares.get(name, 0) + percent

    return sorted(shares.items(), key=lambda kv: kv[1], reverse=True)


def image_of(revision: Record | None) -> str:
    containers = (revision or {}).get("containers") or [{}]

    return str(containers[0].get("image") or "")


def tag_of(image: str) -> str | None:
    tail = image.rsplit("/", 1)[-1]

    return tail.split(":", 1)[1].split("@", 1)[0] if ":" in tail else None


def ready(revision: Record) -> bool:
    for condition in revision.get("conditions") or []:
        if condition.get("type") == "Ready":
            return condition.get("state") == SUCCEEDED

    return not revision.get("reconciling")


def state_of(service: Record) -> str:
    """`ready`, `deploying` or `failed`, from the service's terminal condition."""
    state = (service.get("terminalCondition") or {}).get("state")

    if service.get("reconciling") or state not in (SUCCEEDED, FAILED):
        return "deploying"

    return "ready" if state == SUCCEEDED else "failed"


def message_of(service: Record) -> str:
    return str((service.get("terminalCondition") or {}).get("message") or "")
