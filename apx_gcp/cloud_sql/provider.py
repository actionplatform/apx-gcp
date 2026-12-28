"""`gcp-cloud-sql`: each database is its own Cloud SQL for PostgreSQL instance, in the project of the connection."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import replace

from action_platform.abc.network import Origin
from action_platform.database_provider import (
    Access,
    DatabaseInfo,
    DatabaseProvider,
    DatabaseProviderError,
    DatabaseSpec,
    Reach,
    Step,
)

from apx_gcp.cloud_sql.instances import (
    BACKUP_DAYS,
    Instances,
    StaleSettings,
    protected,
)
from apx_gcp.cloud_sql.naming import instance_of, labels_of
from apx_gcp.cloud_sql.settings import (
    ANYWHERE,
    DATABASE_OPTIONS,
    PRIVATE_OPTIONS,
    DatabaseSettings,
    blocks_of,
)
from apx_gcp.cloud_sql.state import CREATING, DELETING, FAILED, info_of
from apx_gcp.shared.account.api import GoogleError, Record, Request, request
from apx_gcp.shared.account.connect import project_option
from apx_gcp.shared.account.federation import Identity, ServiceAccount
from apx_gcp.shared.account.project import Project, ProjectUnknown
from apx_gcp.shared.naming.labels import MANAGED_BY
from apx_gcp.shared.naming.owner import Owner

SERVICE = "sql"
BUILT_IN = "postgres"
VERSION = re.compile(r"\d{2}")
DISK_GB = "10"
READS = 3
log = logging.getLogger(__name__)


class CloudSqlProvider(DatabaseProvider):
    """The app connects as `postgres` to the database `postgres`, the two every instance is born with: making others takes permissions Google cannot limit to the organization's instances."""

    slug = "gcp-cloud-sql"
    name = "Google Cloud SQL"
    options = (project_option(SERVICE),)
    database_options = DATABASE_OPTIONS
    private_options = PRIVATE_OPTIONS
    access = ("public", "private")

    def __init__(
        self,
        settings: Mapping[str, str],
        identity: Identity | None = None,
        send: Request = request,
    ) -> None:
        super().__init__(settings, identity)

        try:
            project = Project.parse(self.settings.get("project"))
        except ProjectUnknown as e:
            raise DatabaseProviderError(str(e)) from e

        self.account = ServiceAccount(project, SERVICE, identity, send)
        self.instances = Instances(self.account, time.sleep)

    @property
    def owner(self) -> Owner:
        try:
            return self.account.owner
        except GoogleError as e:
            raise DatabaseProviderError(str(e)) from e

    def reach(self, access: Access, origin: Origin) -> Reach:
        if access == "public":
            return Reach(True)

        return Reach(
            False,
            "a private Cloud SQL database answers only inside its VPC network, and the "
            f"platform cannot put {origin.target or 'this app'} in one",
        )

    def validate(self, access: Access, options: Mapping[str, str]) -> None:
        DatabaseSettings.parse(options)

    def url(self, spec: DatabaseSpec, info: DatabaseInfo) -> str:
        return super().url(replace(spec, username=BUILT_IN, name=BUILT_IN), info)

    def check(self) -> list[Step]:
        """The steps up to the first that fails; nothing is created."""
        wanted: tuple[tuple[str, Callable[[], str]], ...] = (
            ("assume service account", self._assume),
            ("read databases", self._read),
        )
        steps: list[Step] = []

        for name, run in wanted:
            try:
                steps.append(Step(name, True, run()))
            except (DatabaseProviderError, GoogleError) as e:
                return [*steps, Step(name, False, str(e))]

        return steps

    def ensure(self, spec: DatabaseSpec) -> DatabaseInfo:
        if spec.external_ref:
            return self.status(spec)

        body = self._wanted(spec)
        name = body["name"]
        found = self.instances.find(name)

        if found is None:
            if self.instances.create(body):
                return info_of({"name": name, "state": CREATING}, spec.access)

            found = self.instances.find(name)

        if found is None:
            raise DatabaseProviderError(
                f"{name} is being created by another call: try again"
            )

        owned(found, spec)

        if is_public(found) != (spec.access == "public"):
            raise DatabaseProviderError(f"{name} exists and is not {spec.access}")

        if found.get("state") == DELETING:
            raise DatabaseProviderError(
                f"{name} is being deleted: create the database again when it is gone"
            )

        return info_of(found, spec.access)

    def status(self, spec: DatabaseSpec) -> DatabaseInfo:
        name = self.name_of(spec)
        found = self.instances.find(name)

        if found is None:
            return missing(name)

        return info_of(found, spec.access)

    def narrow(self, spec: DatabaseSpec) -> DatabaseInfo | None:
        """Take only the networks of `spec` and the ones added by hand, no longer any address; None when there is nothing to close."""
        if spec.access != "public" or not spec.sources:
            return None

        blocks = blocks_of(spec.sources)
        name = self.name_of(spec)

        for _ in range(READS - 1):
            try:
                return self._narrowed(spec, name, blocks)
            except StaleSettings as e:
                log.info("%s changed while being narrowed, read again: %s", name, e)

        return self._narrowed(spec, name, blocks)

    def _narrowed(
        self, spec: DatabaseSpec, name: str, blocks: tuple[str, ...]
    ) -> DatabaseInfo:
        found = self.instances.find(name)

        if found is None:
            return missing(name)

        managed(found)
        addresses = addresses_in(found)
        held = addresses.get("authorizedNetworks") or []
        kept = [n for n in held if n.get("value") != ANYWHERE or ANYWHERE in blocks]

        if len(kept) == len(held):
            return info_of(found, spec.access)

        known = {network.get("value") for network in kept}
        added = [{"value": block} for block in blocks if block not in known]
        self.instances.readdress(
            name,
            {**addresses, "authorizedNetworks": [*kept, *added]},
            str(found["settings"]["settingsVersion"]),
        )

        return info_of(found, spec.access)

    def delete(self, spec: DatabaseSpec) -> None:
        name = self.name_of(spec)
        found = self.instances.find(name)
        state = (found or {}).get("state")

        if found is None or state == DELETING:
            return

        if spec.external_ref:
            managed(found)
        else:
            owned(found, spec)

        if state == FAILED:
            raise DatabaseProviderError(
                f"{name} has failed, so Cloud SQL cannot take its final backup: "
                "delete it in the Google Cloud console, which loses its data"
            )

        if state == CREATING:
            raise DatabaseProviderError(
                f"{name} is still being created: delete it when it is ready"
            )

        self.instances.delete(name, protected(found))
        log.info(
            "%s is being deleted; its final backup stays %s days", name, BACKUP_DAYS
        )

    def name_of(self, spec: DatabaseSpec) -> str:
        return spec.external_ref or instance_of(self.owner, spec)

    def _wanted(self, spec: DatabaseSpec) -> Record:
        """The instance as it is asked for; what Cloud SQL would refuse is refused before any call."""
        if spec.engine != "postgres":
            raise DatabaseProviderError(
                f"{self.slug} has no engine {spec.engine!r}: postgres"
            )

        if not VERSION.fullmatch(spec.version):
            raise DatabaseProviderError(
                f"{spec.version!r} is not a major version of PostgreSQL such as 17"
            )

        if not spec.password:
            raise DatabaseProviderError("Cloud SQL needs a password for the database")

        settings = DatabaseSettings.parse(spec.options)

        return {
            "name": self.name_of(spec),
            "region": settings.region,
            "databaseVersion": f"POSTGRES_{spec.version}",
            "rootPassword": spec.password,
            "settings": {
                "edition": "ENTERPRISE",
                "tier": settings.tier,
                "availabilityType": "ZONAL",
                "dataDiskSizeGb": DISK_GB,
                "storageAutoResize": True,
                "deletionProtectionEnabled": True,
                "backupConfiguration": {"enabled": True},
                "ipConfiguration": settings.addresses(
                    spec.access, self.account.project.id, spec.sources
                ),
                "userLabels": labels_of(spec),
            },
        }

    def _assume(self) -> str:
        return self.account.email if self.account.token else ""

    def _read(self) -> str:
        self.instances.find(f"{self.owner.stem}-check")

        return f"instances named {self.owner.stem}-*"


def labels_in(found: Record) -> dict[str, str]:
    return dict((found.get("settings") or {}).get("userLabels") or {})


def missing(name: str) -> DatabaseInfo:
    return DatabaseInfo(
        name, "error", tls=True, detail=f"Cloud SQL has no instance {name}"
    )


def addresses_in(found: Record) -> Record:
    return dict((found.get("settings") or {}).get("ipConfiguration") or {})


def is_public(found: Record) -> bool:
    return bool(addresses_in(found).get("ipv4Enabled"))


def managed(found: Record) -> None:
    if labels_in(found).get("managed-by") != MANAGED_BY:
        raise DatabaseProviderError(f"{found['name']} was not created by the platform")


def owned(found: Record, spec: DatabaseSpec) -> None:
    held = labels_in(found)

    if any(held.get(key) != value for key, value in labels_of(spec).items()):
        raise DatabaseProviderError(
            f"{found['name']} exists and its labels do not name this database"
        )
