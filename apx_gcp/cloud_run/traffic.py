"""Moving requests between a service's revisions: back to an earlier release, or split with the one before."""

from __future__ import annotations

from action_platform.core.exception import DeployError

from apx_gcp.cloud_run.records import (
    image_of,
    ready,
    serving,
    shifted,
    short,
    tag_of,
)
from apx_gcp.cloud_run.services import Services
from apx_gcp.cloud_run.spec import Spec
from apx_gcp.shared.account.api import Record


class Traffic:
    def __init__(self, services: Services, spec: Spec) -> None:
        self.services = services
        self.spec = spec

    def split(self, weight: int) -> str:
        """`weight` percent to the newest ready revision, whose name it answers, and the rest to the one that served before it."""
        service = self.services.require(self.spec)
        latest = short(service.get("latestReadyRevision"))

        if not latest:
            raise DeployError(f"{self.spec.service} has no ready revision")

        weight = max(0, min(100, int(weight)))
        before = self._before(service, latest) if weight < 100 else latest
        self._shift(service, [(latest, weight), (before, 100 - weight)])

        return latest

    def back(self, version: str | None) -> str:
        """Every request to the newest revision that runs `version`, or the release before the one serving; the revision's name."""
        service = self.services.require(self.spec)
        revisions = self._ready()

        if version:
            found = [r for r in revisions if tag_of(image_of(r)) == version]
        else:
            found = earlier(revisions, serving(service))

        if not found:
            raise DeployError(
                f"no ready revision of {self.spec.service} runs "
                f"{version or 'an earlier version'}"
            )

        revision = short(found[0]["name"])
        self._shift(service, [(revision, 100)])

        return revision

    def share(self, shares: list[tuple[str, int]]) -> None:
        self._shift(self.services.require(self.spec), shares)

    def _ready(self) -> list[Record]:
        return [r for r in self.services.revisions(self.spec) if ready(r)]

    def _before(self, service: Record, latest: str) -> str:
        shares = [name for name, _ in serving(service)]

        for name in [*shares, *(short(r["name"]) for r in self._ready())]:
            if name != latest:
                return name

        raise DeployError(
            f"only {latest} serves {self.spec.service}: nothing to split with"
        )

    def _shift(self, service: Record, shares: list[tuple[str, int]]) -> None:
        problem = self.services.apply(self.spec, shifted(service, shares))

        if problem:
            raise DeployError(f"moving traffic on {self.spec.service}: {problem}")


def earlier(revisions: list[Record], shares: list[tuple[str, int]]) -> list[Record]:
    """The revisions older than the one serving that run another image."""
    names = [short(r["name"]) for r in revisions]
    current = shares[0][0] if shares else ""

    if current not in names:
        return revisions

    at = names.index(current)
    image = image_of(revisions[at])

    return [r for r in revisions[at + 1 :] if image_of(r) != image]
