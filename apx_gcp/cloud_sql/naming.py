"""What an instance is called and labelled: `ap-<platform>-<organization>-<app>-<scope>-<hash>`. The project's id and the name together take at most 98 characters, so the readable part is cut and the hash of the project, app and scope keeps two databases apart."""

from __future__ import annotations

import re

from action_platform.database_provider import DatabaseSpec

from apx_gcp.shared.naming.labels import labels
from apx_gcp.shared.naming.owner import Owner, digest

MAX_NAME = 63


def instance_of(owner: Owner, spec: DatabaseSpec) -> str:
    head = f"{owner.stem}-"
    tail = f"-{digest('/'.join((spec.project, spec.app, spec.scope)))}"
    readable = re.sub(r"[^a-z0-9]+", "-", f"{spec.app}-{spec.scope}".lower())

    return head + readable[: MAX_NAME - len(head + tail)].strip("-") + tail


def labels_of(spec: DatabaseSpec) -> dict[str, str]:
    """`ap-database` is the name the platform makes once per database, so an instance tells which password it holds."""
    return labels(
        organization=spec.organization,
        project=spec.project,
        app=spec.app,
        scope=spec.scope,
        database=spec.name,
    )
