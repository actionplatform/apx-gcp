"""Cloud SQL Admin calls on one instance, Google's errors turned into `DatabaseProviderError` without the password."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from action_platform.database_provider import DatabaseProviderError

from apx_gcp.shared.account.api import GoogleError, Record
from apx_gcp.shared.account.federation import ServiceAccount

URL = "https://sqladmin.googleapis.com/v1"
MISSING = 404
CONFLICT = 409
STALE = 412
BACKUP_DAYS = 30
WATCHED = 6
DONE = "DONE"
ATTEMPTS = 24
INTERVAL = 5
log = logging.getLogger(__name__)


class StaleSettings(DatabaseProviderError):
    """The instance's settings changed since they were read."""


class Instances:
    def __init__(
        self, account: ServiceAccount, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self.account = account
        self.sleep = sleep
        self.project = f"{URL}/projects/{account.project.id}"
        self.root = f"{self.project}/instances"

    def find(self, name: str) -> Record | None:
        try:
            return self.account.call("GET", f"{self.root}/{name}")
        except GoogleError as e:
            if e.status == MISSING:
                return None

            raise DatabaseProviderError(str(e)) from e

    def create(self, body: Record) -> bool:
        """Whether this call started it; false when the name is taken."""
        try:
            self.account.call("POST", self.root, body)
        except GoogleError as e:
            if e.status == CONFLICT:
                return False

            raise DatabaseProviderError(str(e)) from e

        return True

    def readdress(self, name: str, addresses: Record, version: str) -> None:
        """Replace the instance's `ipConfiguration`, which Cloud SQL applies without a restart, only while its settings are still at `version`; returns once Cloud SQL confirms it."""
        body = {"settings": {"ipConfiguration": addresses, "settingsVersion": version}}

        try:
            started = self._patiently("PATCH", name, body)
        except GoogleError as e:
            if e.status == STALE:
                raise StaleSettings(str(e)) from e

            raise DatabaseProviderError(str(e)) from e

        problem = self._problem_of(str(started.get("name") or ""), ATTEMPTS)

        if problem is None:
            raise DatabaseProviderError(
                f"{name} has not confirmed its new addresses yet: try again"
            )

        if problem:
            raise DatabaseProviderError(f"{name} kept its addresses: {problem}")

    def delete(self, name: str, protected: bool) -> None:
        """Delete the instance after a final backup; one Google keeps is protected again."""
        try:
            if protected:
                self._protect(name, False)
                self._wait_unprotected(name)

            self._delete(name)
        except DatabaseProviderError:
            self._protect_again(name)
            raise

    def _delete(self, name: str) -> None:
        query = {
            "enableFinalBackup": "true",
            "finalBackupTtlDays": BACKUP_DAYS,
            "finalBackupDescription": "deleted by the platform",
        }

        try:
            started = self._patiently("DELETE", name, query=query)
        except GoogleError as e:
            if e.status == MISSING:
                return

            raise DatabaseProviderError(str(e)) from e

        problem = self._problem_of(str(started.get("name") or ""))

        if problem:
            raise DatabaseProviderError(f"{name} was not deleted: {problem}")

    def _patiently(
        self,
        method: str,
        name: str,
        body: Record | None = None,
        query: Record | None = None,
    ) -> Record:
        """The answer; Google refuses an operation while another one runs, so a conflict is asked again."""
        for attempt in range(ATTEMPTS):
            try:
                return self.account.call(
                    method, f"{self.root}/{name}", body=body, query=query
                )
            except GoogleError as e:
                if e.status != CONFLICT or attempt == ATTEMPTS - 1:
                    raise

            self.sleep(INTERVAL)

        raise AssertionError("unreachable")

    def _problem_of(self, operation: str, asked: int = WATCHED) -> str | None:
        """Why the operation failed, empty when it ended well; None when it still runs after `asked` looks or cannot be read."""
        for _ in range(asked):
            try:
                found = self.account.call(
                    "GET", f"{self.project}/operations/{operation}"
                )
            except GoogleError as e:
                log.info("operation %s not read: %s", operation, e)

                return None

            errors = (found.get("error") or {}).get("errors") or []

            if errors:
                return "; ".join(str(e.get("message") or e.get("code")) for e in errors)

            if found.get("status") == DONE:
                return ""

            self.sleep(INTERVAL)

        return None

    def _protect(self, name: str, on: bool) -> None:
        body = {"settings": {"deletionProtectionEnabled": on}}

        try:
            self._patiently("PATCH", name, body)
        except GoogleError as e:
            raise DatabaseProviderError(str(e)) from e

    def _protect_again(self, name: str) -> None:
        try:
            self._protect(name, True)
        except DatabaseProviderError as e:
            log.warning("%s may be left without deletion protection: %s", name, e)

    def _wait_unprotected(self, name: str) -> None:
        for _ in range(ATTEMPTS):
            if not protected(self.find(name) or {}):
                return

            self.sleep(INTERVAL)

        raise DatabaseProviderError(
            f"{name} did not leave deletion protection in {ATTEMPTS * INTERVAL} seconds: delete it again"
        )


def protected(found: Record) -> bool:
    return bool((found.get("settings") or {}).get("deletionProtectionEnabled"))
