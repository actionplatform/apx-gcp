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
BACKUP_DAYS = 30
ATTEMPTS = 24
INTERVAL = 5
log = logging.getLogger(__name__)


class Instances:
    def __init__(
        self, account: ServiceAccount, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self.account = account
        self.sleep = sleep
        self.root = f"{URL}/projects/{account.project.id}/instances"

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
        """Google refuses a second operation while the one before it runs, so a conflict is asked again."""
        query = {
            "enableFinalBackup": "true",
            "finalBackupTtlDays": BACKUP_DAYS,
            "finalBackupDescription": "deleted by the platform",
        }

        for _ in range(ATTEMPTS):
            try:
                self.account.call("DELETE", f"{self.root}/{name}", query=query)
            except GoogleError as e:
                if e.status == MISSING:
                    return

                if e.status != CONFLICT:
                    raise DatabaseProviderError(str(e)) from e
            else:
                return

            self.sleep(INTERVAL)

        raise DatabaseProviderError(
            f"{name} is busy with another operation: delete it again later"
        )

    def _protect(self, name: str, on: bool) -> None:
        body = {"settings": {"deletionProtectionEnabled": on}}

        try:
            self.account.call("PATCH", f"{self.root}/{name}", body)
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
