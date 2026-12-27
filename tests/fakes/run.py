"""The Cloud Run Admin API v2, Artifact Registry tags and `testIamPermissions` in memory, one entry per host for `FakeGoogle`."""

from __future__ import annotations

import copy
import itertools
from urllib.parse import unquote

from fakes.google import error

from apx_gcp.cloud_run.permissions import ACT_AS, DEPLOY

READY = {"type": "Ready", "state": "CONDITION_SUCCEEDED"}
BROKEN = "The user-provided container failed to start and listen on the port"


class FakeRun:
    def __init__(
        self,
        tags: tuple[str, ...] = ("1.0.0", "1.1.0"),
        failing: tuple[str, ...] = (),
        granted: tuple[str, ...] = DEPLOY,
        acting: tuple[str, ...] | None = (ACT_AS,),
        reconciling: bool = False,
    ) -> None:
        self.tags = tags
        self.failing = failing
        self.granted = granted
        self.acting = acting
        self.reconciling = reconciling
        self.services: dict[str, dict] = {}
        self.revisions: dict[str, list[dict]] = {}
        self.operations: dict[str, dict] = {}
        self.asked: list[str] = []
        self.counter = itertools.count(1)

    @property
    def hosts(self) -> dict:
        return {
            "run": self.run,
            "artifactregistry": self.images,
            "cloudresourcemanager": lambda *call: self._test(call, self.granted),
            "iam": self.accounts,
        }

    def _test(self, call, held) -> dict:
        found = [p for p in call[2]["permissions"] if p in held]

        return {"permissions": found} if found else {}

    def accounts(self, method, path, body, query) -> dict:
        if self.acting is None:
            raise error(404, "Unknown service account")

        return self._test((method, path, body), self.acting)

    def images(self, method, path, body, query) -> dict:
        self.asked.append(unquote(path))

        if path.rsplit("/", 1)[1] not in self.tags:
            raise error(404, "Requested entity was not found.")

        return {"name": path}

    def run(self, method, path, body, query) -> dict:
        path = path.removeprefix("/v2/")

        if "/operations/" in path:
            return {**self.operations[path], "done": True}

        if path.endswith("/revisions"):
            return self._page(path.removesuffix("/revisions"), query)

        if "/revisions/" in path:
            return self._revision(path)

        if path not in self.services and query.get("allowMissing") != "true":
            raise error(404, f"Resource '{path}' of kind 'SERVICE' does not exist.")

        if method == "GET":
            return copy.deepcopy(self.services[path])

        if method == "DELETE":
            del self.services[path]

            return self._started({})

        return self._started(self._applied(path, body))

    def _page(self, service: str, query: dict) -> dict:
        """One revision a page, as a long list is answered."""
        at = int(query.get("pageToken") or 0)
        rows = self.revisions.get(service, [])
        more = {"nextPageToken": str(at + 1)} if at + 1 < len(rows) else {}

        return {"revisions": copy.deepcopy(rows[at : at + 1]), **more}

    def _revision(self, path: str) -> dict:
        for row in self.revisions.get(path.split("/revisions/")[0], []):
            if row["name"] == path:
                return copy.deepcopy(row)

        raise error(404, f"Revision {path} not found.")

    def _started(self, outcome: dict) -> dict:
        name = f"projects/p/locations/l/operations/{next(self.counter)}"
        self.operations[name] = {"name": name, **outcome}

        return {"name": name}

    def _applied(self, name: str, body: dict) -> dict:
        body = copy.deepcopy(body)
        before = self.services.get(name) or {}
        rows = self.revisions.setdefault(name, [])
        service = {
            **body,
            "uid": "u",
            "uri": f"https://{name.rsplit('/', 1)[1]}.a.run.app",
            "reconciling": self.reconciling,
            "latestReadyRevision": before.get("latestReadyRevision"),
            "terminalCondition": READY,
        }
        self.services[name] = service

        if body["template"] != before.get("template"):
            row = self._made(name, len(rows) + 1, body["template"])
            rows.append(row)

            if row["conditions"][0] != READY:
                service["terminalCondition"] = {
                    **row["conditions"][0],
                    "message": BROKEN,
                }
                service["trafficStatuses"] = before.get("trafficStatuses", [])

                return {"error": {"code": 9, "message": BROKEN}}

            service["latestReadyRevision"] = row["name"]

        service["trafficStatuses"] = body["traffic"]

        return {}

    def _made(self, service: str, number: int, template: dict) -> dict:
        image = template["containers"][0]["image"]
        broken = image.rsplit(":", 1)[1] in self.failing
        condition = {"type": "Ready", "state": "CONDITION_FAILED"} if broken else READY

        return {
            "name": f"{service}/revisions/r{number}",
            "createTime": f"2026-11-24T20:{number:02d}:00Z",
            "containers": template["containers"],
            "conditions": [condition],
        }
