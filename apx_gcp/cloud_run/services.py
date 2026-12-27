"""The Cloud Run Admin API v2: one service per scope, replaced whole on every deploy, its long-running operations followed to the end."""

from __future__ import annotations

import time

from action_platform.core.exception import DeployError

from apx_gcp.cloud_run.spec import Spec
from apx_gcp.shared.account.api import GoogleError, Record, pages
from apx_gcp.shared.account.federation import ServiceAccount

RUN = "https://run.googleapis.com/v2"
TIMEOUT = 900


class Services:
    def __init__(self, account: ServiceAccount, pause: float = 5) -> None:
        self.account = account
        self.pause = pause

    def get(self, spec: Spec) -> Record | None:
        return self._found(spec.name)

    def require(self, spec: Spec) -> Record:
        service = self.get(spec)

        if service is None:
            raise DeployError(f"no Cloud Run service {spec.service} in {spec.parent}")

        return service

    def apply(self, spec: Spec, service: Record) -> str | None:
        """Create or replace the service; None once it is done, else Google's reason."""
        started = self.account.call(
            "PATCH", f"{RUN}/{spec.name}", service, {"allowMissing": "true"}
        )

        return self._finish(started)

    def delete(self, spec: Spec) -> str | None:
        """None once the service is gone or when there was none, else Google's reason."""
        try:
            started = self.account.call("DELETE", f"{RUN}/{spec.name}")
        except GoogleError as e:
            if e.status == 404:
                return None

            raise

        return self._finish(started)

    def revisions(self, spec: Spec) -> list[Record]:
        """The service's revisions, newest first."""
        url = f"{RUN}/{spec.name}/revisions"
        found = pages(lambda q: self.account.call("GET", url, query=q), "revisions")

        return sorted(found, key=lambda r: str(r.get("createTime") or ""), reverse=True)

    def revision(self, spec: Spec, name: str) -> Record | None:
        return self._found(f"{spec.name}/revisions/{name}")

    def _found(self, name: str) -> Record | None:
        try:
            return self.account.call("GET", f"{RUN}/{name}")
        except GoogleError as e:
            if e.status == 404:
                return None

            raise

    def _finish(self, operation: Record) -> str | None:
        deadline = time.monotonic() + TIMEOUT

        while not operation.get("done"):
            if time.monotonic() > deadline:
                return f"{operation.get('name')} still running after {TIMEOUT}s"

            time.sleep(self.pause)
            operation = self.account.call("GET", f"{RUN}/{operation['name']}")

        problem = operation.get("error")

        return str(problem.get("message") or problem) if problem else None
