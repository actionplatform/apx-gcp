"""Cloud DNS calls on the project's public zones and their record sets, Google's errors turned into `DomainProviderError`."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from urllib.parse import quote

from action_platform.domain_provider import DomainProviderError

from apx_gcp.cloud_dns.names import absolute
from apx_gcp.shared.account.api import GoogleError, Record, pages
from apx_gcp.shared.account.federation import ServiceAccount

URL = "https://dns.googleapis.com/dns/v1"
MISSING = 404


class Zones:
    def __init__(self, account: ServiceAccount) -> None:
        self.account = account
        self.root = f"{URL}/projects/{account.project.id}/managedZones"

    def public(self, **query: str) -> list[Record]:
        """The zones the internet may ask, never the ones private to a network."""
        return [
            zone
            for zone in self._pages("", "managedZones", **query)
            if zone.get("visibility", "public") == "public"
        ]

    def named(self, domain: str) -> str:
        """The name Cloud DNS gives the one public zone of `domain`."""
        found = self.public(dnsName=absolute(domain))

        if not found:
            raise DomainProviderError(
                f"{self.account.project.id} has no public Cloud DNS zone for {domain}"
            )

        if len(found) > 1:
            names = ", ".join(str(zone["name"]) for zone in found)

            raise DomainProviderError(
                f"{domain} has more than one public zone ({names}): "
                "keep the one its registrar points at"
            )

        return str(found[0]["name"])

    def records(self, zone: str) -> list[Record]:
        return list(self._pages(f"{quote(zone, safe='')}/rrsets", "rrsets"))

    def record(self, zone: str, name: str, type: str) -> Record | None:
        return self._found("GET", record_path(zone, name, type))

    def create(self, zone: str, record: Record) -> None:
        self._call("POST", f"{quote(zone, safe='')}/rrsets", record)

    def replace(self, zone: str, record: Record) -> None:
        path = record_path(zone, record["name"], record["type"])
        self._call("PATCH", path, record)

    def delete(self, zone: str, name: str, type: str) -> None:
        self._found("DELETE", record_path(zone, name, type))

    def _pages(self, path: str, key: str, **query: Any) -> Iterator[Record]:
        yield from pages(
            lambda asked: self._call("GET", path, query=asked), key, **query
        )

    def _found(self, method: str, path: str) -> Record | None:
        """The answer; None when the record is not there."""
        try:
            return self._call(method, path)
        except DomainProviderError as e:
            cause = e.__cause__

            if isinstance(cause, GoogleError) and cause.status == MISSING:
                return None

            raise

    def _call(
        self,
        method: str,
        path: str,
        body: Record | None = None,
        query: Record | None = None,
    ) -> Record:
        url = f"{self.root}/{path}".rstrip("/")

        try:
            return self.account.call(method, url, body=body, query=query)
        except GoogleError as e:
            raise DomainProviderError(str(e)) from e


def record_path(zone: str, name: str, type: str) -> str:
    return f"{quote(zone, safe='')}/rrsets/{quote(name, safe='')}/{type}"
