"""The Cloud SQL Admin API in memory: an instance is `PENDING_CREATE` until `finish`, and `busy` counts the deletes refused while another operation runs."""

from __future__ import annotations

import copy
from typing import Any

from fakes.google import OWNER, PROJECT, error

ROOT = f"/v1/projects/{PROJECT}/instances"
ADDRESSES = [
    {"type": "OUTGOING", "ipAddress": "198.51.100.9"},
    {"type": "PRIMARY", "ipAddress": "198.51.100.7"},
    {"type": "PRIVATE", "ipAddress": "10.0.0.7"},
]


class FakeSql:
    def __init__(self) -> None:
        self.instances: dict[str, dict[str, Any]] = {}
        self.passwords: list[str] = []
        self.deleted: list[dict[str, Any]] = []
        self.refused: dict[str, int] = {}
        self.busy = 0
        self.edits: list[str] = []
        self.patches = 0
        self.unread = False
        self.operation: dict[str, Any] = {"status": "DONE"}

    def __call__(self, method, path, body, query) -> dict[str, Any]:
        if "/operations/" in path:
            if self.unread:
                raise error(503, "The operation cannot be read.")

            return self.operation

        name = path.removeprefix(ROOT).strip("/") or body["name"]

        if method in self.refused:
            raise error(self.refused[method], f"{method} refused")

        if not name.startswith(f"{OWNER.stem}-"):
            raise error(403, "The client is not authorized to make this request.")

        if method == "POST":
            return self._create(name, copy.deepcopy(body))

        if name not in self.instances:
            raise error(404, "The Cloud SQL instance does not exist.")

        if method == "GET":
            return copy.deepcopy(self.instances[name])

        if method == "PATCH":
            if self.busy:
                self.busy -= 1

                raise error(409, "Another operation is in progress.")

            self._patch(name, copy.deepcopy(body["settings"]))

            return {"name": "operation"}

        return self._delete(name, query)

    def _patch(self, name: str, wanted: dict) -> None:
        settings = self.instances[name]["settings"]
        self.patches += 1

        if self.edits:
            networks = settings["ipConfiguration"]["authorizedNetworks"]
            networks.append({"value": self.edits.pop(0)})
            self._bump(settings)

        version = wanted.pop("settingsVersion", None)

        if version is not None and version != settings["settingsVersion"]:
            raise error(412, "Condition does not match.")

        settings.update(wanted)
        self._bump(settings)

    def _bump(self, settings: dict) -> None:
        settings["settingsVersion"] = str(int(settings["settingsVersion"]) + 1)

    def finish(self, state: str = "RUNNABLE") -> None:
        for found in self.instances.values():
            wanted = found["settings"]["ipConfiguration"]
            hidden = "PRIVATE" if wanted["ipv4Enabled"] else "PRIMARY"
            found["state"] = state
            found["ipAddresses"] = [a for a in ADDRESSES if a["type"] != hidden]

    def _create(self, name: str, body: dict) -> dict[str, Any]:
        if name in self.instances:
            raise error(409, "The Cloud SQL instance already exists.")

        self.passwords.append(body.pop("rootPassword"))
        body["settings"]["settingsVersion"] = "1"
        self.instances[name] = {**body, "state": "PENDING_CREATE"}

        return {"name": "operation"}

    def _delete(self, name: str, query: dict) -> dict[str, Any]:
        if self.busy:
            self.busy -= 1

            raise error(409, "Another operation is in progress.")

        if self.instances[name]["settings"]["deletionProtectionEnabled"]:
            raise error(400, "The instance is protected.")

        if "error" not in self.operation:
            del self.instances[name]

        self.deleted.append({"name": name, **query})

        return {"name": "operation"}
