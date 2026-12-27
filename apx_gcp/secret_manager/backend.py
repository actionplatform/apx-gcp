"""`gcp-secret-manager`: values as secrets in Google Secret Manager, in the project of the connection."""

from __future__ import annotations

import builtins
import re
from collections.abc import Mapping
from datetime import datetime

from action_platform.core.secrets import (
    BackendCheck,
    Identity,
    SecretBackend,
    SecretBackendError,
    SecretMetadata,
    SecretRef,
)

from apx_gcp.secret_manager.check import ConnectionCheck
from apx_gcp.secret_manager.names import checked, name_of, prefix_of
from apx_gcp.secret_manager.store import SecretStore, number_of
from apx_gcp.shared.account.api import GoogleError, Record, Request, request
from apx_gcp.shared.account.connect import project_option
from apx_gcp.shared.account.federation import ServiceAccount
from apx_gcp.shared.account.project import Project, ProjectUnknown
from apx_gcp.shared.naming.labels import labels

SERVICE = "secrets"
LIMIT = 65536
FRACTION = re.compile(r"\.\d+")


def written_at(version: Record) -> datetime | None:
    """When the version was made; Google answers nanoseconds, which `datetime` does not hold."""
    value = FRACTION.sub("", str(version.get("createTime") or ""))

    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def metadata_of(ref: SecretRef, version: Record) -> SecretMetadata:
    return SecretMetadata(ref, str(number_of(version) or ""), written_at(version))


class SecretManagerBackend(SecretBackend):
    slug = "gcp-secret-manager"
    name = "Google Secret Manager"
    options = (project_option(SERVICE),)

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
            raise SecretBackendError(str(e)) from e

        self.account = ServiceAccount(project, SERVICE, identity, send)
        self.store = SecretStore(self.account)

    @property
    def stem(self) -> str:
        try:
            return self.account.owner.stem
        except GoogleError as e:
            raise SecretBackendError(str(e)) from e

    def name_of(self, ref: SecretRef) -> str:
        """The id of the secret, a name Secret Manager cannot hold refused before any token is signed."""
        checked(ref)

        return name_of(self.stem, ref)

    def put(self, ref: SecretRef, value: str) -> SecretMetadata:
        size = len(value.encode("utf-8"))

        if size > LIMIT:
            raise SecretBackendError(
                f"{ref.name} is {size} bytes; Secret Manager holds {LIMIT}"
            )

        version = self.store.put(
            self.name_of(ref), value, labels(app=ref.app, scope=ref.scope)
        )

        return metadata_of(ref, version)

    def get(self, ref: SecretRef) -> str:
        value = self.store.get(self.name_of(ref))

        if value is None:
            raise SecretBackendError(f"no value for {ref.name} in {ref.scope}")

        return value

    def delete(self, ref: SecretRef) -> None:
        self.store.delete(self.name_of(ref))

    def list(self, app: str, scope: str) -> builtins.list[SecretMetadata]:
        prefix = prefix_of(self.stem, app, scope)
        found = []

        for name in self.store.under(prefix):
            version = self.store.latest(name)

            if version is not None:
                ref = SecretRef(app, scope, name.removeprefix(prefix))
                found.append(metadata_of(ref, version))

        return found

    def metadata(self, ref: SecretRef) -> SecretMetadata | None:
        version = self.store.latest(self.name_of(ref))

        return None if version is None else metadata_of(ref, version)

    def check(self) -> BackendCheck:
        return ConnectionCheck(self.account).run()
