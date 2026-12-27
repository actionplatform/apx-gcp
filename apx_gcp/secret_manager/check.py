"""Whether a `gcp-secret-manager` connection works: act as its service account, then write, read back and delete a throw-away secret, one step each."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from contextlib import suppress
from typing import TypeVar

from action_platform.core.secrets import BackendCheck, SecretBackendError
from action_platform.core.secrets.backend import CheckStatus

from apx_gcp.secret_manager.store import SecretStore
from apx_gcp.shared.account.api import GoogleError
from apx_gcp.shared.account.federation import ServiceAccount
from apx_gcp.shared.naming.labels import labels

DENIED = (401, 403)
T = TypeVar("T")


def refused(error: Exception) -> bool:
    cause = error if isinstance(error, GoogleError) else error.__cause__

    return isinstance(cause, GoogleError) and cause.status in DENIED


class ConnectionCheck:
    def __init__(self, account: ServiceAccount) -> None:
        self.account = account
        self.steps: list[tuple[str, bool]] = []

    def run(self) -> BackendCheck:
        value = secrets.token_hex(16)

        try:
            self._step("assume service account", lambda: self.account.token)
        except GoogleError as e:
            return self._answer("unauthorized" if e.status else "error", str(e))

        store = SecretStore(self.account)
        name = f"{self.account.owner.stem}-check-{secrets.token_hex(8)}"

        try:
            self._step("write", lambda: store.put(name, value, labels()))
            read = self._step("read", lambda: store.get(name))
            self._step("delete", lambda: store.delete(name))
        except SecretBackendError as e:
            with suppress(SecretBackendError):
                store.delete(name)

            return self._answer("unauthorized" if refused(e) else "error", str(e))

        if read != value:
            self.steps[2] = ("read", False)

            return self._answer("error", f"{name} read back a different value")

        return self._answer(
            "connected", f"wrote, read and deleted {name} as {self.account.email}"
        )

    def _step(self, label: str, run: Callable[[], T]) -> T:
        try:
            found = run()
        except (GoogleError, SecretBackendError):
            self.steps.append((label, False))
            raise

        self.steps.append((label, True))

        return found

    def _answer(self, status: CheckStatus, detail: str) -> BackendCheck:
        return BackendCheck(status, detail, list(self.steps))
