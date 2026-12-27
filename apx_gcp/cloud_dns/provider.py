"""`gcp-dns`: the public Cloud DNS zones of the connection's project. It registers no domain, so nothing here buys anything."""

from __future__ import annotations

from collections.abc import Mapping

from action_platform.domain_provider import (
    DnsRecord,
    DomainProvider,
    DomainProviderError,
    Offer,
    PurchaseResult,
    Step,
)

from apx_gcp.cloud_dns.names import (
    decoded,
    encoded,
    record_name,
    record_type,
    relative,
)
from apx_gcp.cloud_dns.zones import Zones
from apx_gcp.shared.account.api import GoogleError, Record, Request, request
from apx_gcp.shared.account.connect import project_option
from apx_gcp.shared.account.federation import Identity, ServiceAccount
from apx_gcp.shared.account.project import Project, ProjectUnknown

SERVICE = "dns"
TTL = 300
UNSOLD = (
    "Cloud DNS sells no domain: buy it at a registrar and point it at the name "
    "servers of its zone"
)


class CloudDnsProvider(DomainProvider):
    slug = "gcp-dns"
    name = "Google Cloud DNS"
    options = (project_option(SERVICE),)

    def __init__(
        self,
        settings: Mapping[str, str],
        identity: Identity | None = None,
        send: Request = request,
    ) -> None:
        super().__init__(settings)

        try:
            project = Project.parse(self.settings.get("project"))
        except ProjectUnknown as e:
            raise DomainProviderError(str(e)) from e

        self.account = ServiceAccount(project, SERVICE, identity, send)
        self.held = Zones(self.account)

    def check(self) -> list[Step]:
        """The steps up to the first that fails; nothing is written."""
        steps: list[Step] = []

        for name, run in (
            ("assume service account", self._assume),
            ("zones", self._read),
        ):
            try:
                steps.append(Step(name, True, run()))
            except (DomainProviderError, GoogleError) as e:
                return [*steps, Step(name, False, str(e))]

        return steps

    def zones(self) -> list[str]:
        return sorted({zone["dnsName"].rstrip(".") for zone in self.held.public()})

    def records(self, zone: str) -> list[DnsRecord]:
        """One record per value; a set that a routing policy answers has no value of its own and is left out."""
        return [
            DnsRecord(
                zone,
                relative(zone, found["name"]),
                found["type"],
                decoded(found["type"], value),
                int(found.get("ttl") or TTL),
            )
            for found in self.held.records(self.held.named(zone))
            for value in found.get("rrdatas") or []
        ]

    def set_record(
        self, zone: str, name: str, type: str, content: str, ttl: int = TTL
    ) -> DnsRecord:
        type = record_type(type)
        full = record_name(zone, name)
        held = self.held.named(zone)
        found = self._writable(held, full, type)
        record = {
            "name": full,
            "type": type,
            "ttl": ttl,
            "rrdatas": [encoded(type, content)],
        }

        if found is None:
            self.held.create(held, record)
        else:
            self.held.replace(held, record)

        return DnsRecord(zone, relative(zone, full), type, content, ttl)

    def delete_record(self, zone: str, name: str, type: str) -> None:
        type = record_type(type)
        full = record_name(zone, name)
        held = self.held.named(zone)

        if self._writable(held, full, type) is not None:
            self.held.delete(held, full, type)

    def availability(self, name: str, tlds: list[str]) -> list[Offer]:
        raise DomainProviderError(UNSOLD)

    def quote(self, domain: str) -> Offer:
        raise DomainProviderError(UNSOLD)

    def purchase(self, domain: str, confirm: bool = False) -> PurchaseResult:
        raise DomainProviderError(UNSOLD)

    def _writable(self, held: str, full: str, type: str) -> Record | None:
        """The set there now, None without one; a set only Google Cloud can edit is refused."""
        found = self.held.record(held, full, type)

        if found and found.get("routingPolicy"):
            raise DomainProviderError(
                f"{full} {type} answers by a routing policy: change it in Google Cloud"
            )

        return found

    def _assume(self) -> str:
        return self.account.email if self.account.token else ""

    def _read(self) -> str:
        found = self.zones()

        return ", ".join(found) or f"{self.account.project.id} has no public zone yet"
