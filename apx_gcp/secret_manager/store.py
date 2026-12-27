"""Secret Manager calls on whole secrets, Google's errors turned into `SecretBackendError` without the value. A secret holds one live version: the ones before it are destroyed once the new one is written."""

from __future__ import annotations

import base64
import binascii
import logging
from collections.abc import Iterator, Mapping

from action_platform.core.secrets import SecretBackendError

from apx_gcp.shared.account.api import GoogleError, Record, pages
from apx_gcp.shared.account.federation import ServiceAccount

URL = "https://secretmanager.googleapis.com/v1"
MISSING = 404
EXISTS = 409
PAGE = 100
DESTROYED = "DESTROYED"
log = logging.getLogger(__name__)


def number_of(version: Record) -> int:
    """The number at the end of a version's resource name."""
    tail = str(version.get("name") or "").rsplit("/", 1)[-1]

    return int(tail) if tail.isdigit() else 0


class SecretStore:
    def __init__(self, account: ServiceAccount) -> None:
        self.account = account
        self.parent = f"projects/{account.project.number}/secrets"

    def put(self, name: str, value: str, labels: Mapping[str, str]) -> Record:
        """The version written, on a secret made first when there is none."""
        found = self._add(name, value)

        if found is None:
            self._create(name, labels)
            found = self._add(name, value)

        if found is None:
            raise SecretBackendError(f"{name} went away while it was written")

        self._destroy_before(name, number_of(found))

        return found

    def get(self, name: str) -> str | None:
        answer = self._found("GET", f"{name}/versions/latest:access")

        if answer is None:
            return None

        try:
            data = str((answer.get("payload") or {}).get("data") or "")

            return base64.b64decode(data, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError) as e:
            raise SecretBackendError(f"{name} does not hold UTF-8 text") from e

    def latest(self, name: str) -> Record | None:
        """The live version without its value."""
        found = self._found("GET", f"{name}/versions/latest")

        return None if found is None or found.get("state") == DESTROYED else found

    def delete(self, name: str) -> None:
        self._found("DELETE", name)

    def under(self, prefix: str) -> Iterator[str]:
        """The names starting with `prefix`."""
        try:
            for row in pages(
                lambda query: self._call("GET", "", query=query),
                "secrets",
                filter=f"name:{prefix}",
                pageSize=PAGE,
            ):
                name = str(row["name"]).rsplit("/", 1)[-1]

                if name.startswith(prefix):
                    yield name
        except GoogleError as e:
            raise SecretBackendError(str(e)) from e

    def _create(self, name: str, labels: Mapping[str, str]) -> None:
        body = {"replication": {"automatic": {}}, "labels": dict(labels)}

        try:
            self._call("POST", "", body=body, query={"secretId": name})
        except GoogleError as e:
            if e.status != EXISTS:
                raise SecretBackendError(str(e)) from e

    def _add(self, name: str, value: str) -> Record | None:
        data = base64.b64encode(value.encode("utf-8")).decode()

        return self._found("POST", f"{name}:addVersion", {"payload": {"data": data}})

    def _destroy_before(self, name: str, number: int) -> None:
        """A version that stays is billed and still holds the old value, but the new one is written: a refusal is logged."""
        try:
            for version in list(
                pages(
                    lambda query: self._call("GET", f"{name}/versions", query=query),
                    "versions",
                    filter=f"NOT state:{DESTROYED}",
                    pageSize=PAGE,
                )
            ):
                if 0 < number_of(version) < number:
                    self._call(
                        "POST", f"{name}/versions/{number_of(version)}:destroy", {}
                    )
        except GoogleError as e:
            log.warning("%s keeps an older version: %s", name, e)

    def _found(
        self, method: str, path: str, body: Record | None = None
    ) -> Record | None:
        """The answer; None when the secret or its version is not there."""
        try:
            return self._call(method, path, body)
        except GoogleError as e:
            if e.status == MISSING:
                return None

            raise SecretBackendError(str(e)) from e

    def _call(
        self,
        method: str,
        path: str,
        body: Record | None = None,
        query: Record | None = None,
    ) -> Record:
        url = f"{URL}/{self.parent}/{path}".rstrip("/")

        return self.account.call(method, url, body=body, query=query)
