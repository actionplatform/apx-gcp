"""Cloud DNS in memory: managed zones and record sets, one row a page."""

from __future__ import annotations

import copy
from typing import Any
from urllib.parse import unquote

from fakes.google import PROJECT, error

ROOT = f"/dns/v1/projects/{PROJECT}/managedZones"


class FakeDns:
    def __init__(self, *zones: tuple[str, str, str]) -> None:
        self.zones = [
            {"name": name, "dnsName": domain, "visibility": visibility}
            for name, domain, visibility in zones
        ]
        self.records: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.denied = False

    def __call__(self, method, path, body, query) -> dict[str, Any]:
        parts = [unquote(p) for p in path.removeprefix(ROOT).strip("/").split("/")]

        if self.denied:
            raise error(403, "Permission 'dns.managedZones.list' denied")

        if parts == [""]:
            wanted = query.get("dnsName")
            rows = [z for z in self.zones if wanted in (None, z["dnsName"])]

            return self._page("managedZones", rows, query)

        assert any(zone["name"] == parts[0] for zone in self.zones)

        if len(parts) == 2 and method == "GET":
            rows = [r for key, r in self.records.items() if key[0] == parts[0]]

            return self._page("rrsets", rows, query)

        if len(parts) == 2:
            return self._create(parts[0], body)

        return self._one(method, (parts[0], parts[2], parts[3]), body)

    def _page(self, key: str, rows: list[dict], query: dict) -> dict[str, Any]:
        at = int(query.get("pageToken") or 0)
        more = {"nextPageToken": str(at + 1)} if at + 1 < len(rows) else {}

        return {key: copy.deepcopy(rows[at : at + 1]), **more}

    def _create(self, zone: str, body: dict) -> dict[str, Any]:
        key = (zone, body["name"], body["type"])

        if key in self.records:
            raise error(409, "The resource record set already exists")

        self.records[key] = dict(body)

        return body

    def _one(self, method: str, key: tuple[str, str, str], body) -> dict[str, Any]:
        if key not in self.records:
            raise error(404, "The 'parameters.name' resource does not exist.")

        if method == "DELETE":
            del self.records[key]

            return {}

        if method == "PATCH":
            self.records[key].update(body)

        return copy.deepcopy(self.records[key])
